#!/usr/bin/env python3
"""SwarmEvolve (text version): program-search loop without KV-cache access.

Per round: fan-out cheap drafts (shared prompt prefix, prefix-cache friendly)
-> deterministic evaluator -> dedupe by hash -> dual pick:
  `chosen` = farthest-point untuk diversitas/guidance,
  `best`   = skor/metrik tertinggi untuk hasil akhir.
-> satu pemanggil summarizer (best + paling berbeda + dead-end, panjang
  terbatas, prefiks prompt stabil untuk cache) -> arsip append-only ->
  sesuaikan SATU parameter per putar (`drafts`, +/-1 dalam [1, 8]).
-> plafon token total + early stop pada kemunduran skor.

Spec: SPEC_DIR/evolve.json (objective wajib; check, metric, direction,
drafts, rounds, rounds_patience, tokens, agent, model, timeout opsisonal).
State: SPEC_DIR/state.json (aman resume), SPEC_DIR/archive.jsonl,
SPEC_DIR/candidates/r{R}d{K}/work.

Usage:
  python3 evolve.py SPEC_DIR [--json]

Skema skor:
- check gagal (exit != 0) -> skor 0.0 (gerak, tidak masuk best/chosen kecuali semua gagal).
- check lolos + metrik tersedia -> skor kontinu (direction `min` diflip agar lebih tinggi = lebih baik).
- check lolos tanpa metrik -> fallback biner 1.0.
"""
import argparse, hashlib, json, os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from run import OPENCODE, parse_stream
DEFAULT_MODEL = os.environ.get("HARNESS_MODEL") or os.environ.get("OPENCODE_MODEL")

VARIATIONS = (
    "simplest working approach",
    "most efficient approach",
    "most robust/validated approach",
    "most minimal code",
    "most readable/clear approach",
)
DRAFTS_MIN, DRAFTS_MAX = 1, 8
GUIDANCE_MAX_CHARS = 1200  # batas blok guidance; prompt prefiks tetap stabil/cache-friendly
DEFAULT_PATIENCE = 2
TOKEN_KEYS = ("input", "output", "reasoning", "cache_read", "cache_write")


def load_json(p, default):
    p = Path(p)
    return json.loads(p.read_text()) if p.exists() else default


def save_json(p, obj):
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2) + "\n")
    tmp.replace(p)


def sha16(s):
    return hashlib.sha256((s or "").encode()).hexdigest()[:16]


def words(s):
    return set(re.findall(r"[a-z0-9]+", (s or "").lower()))


def call_opencode(cmd, work, timeout):
    try:
        p = subprocess.run(cmd, cwd=work, capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return "", {"input": 0, "output": 0, "reasoning": 0,
                    "cache_read": 0, "cache_write": 0, "cost": 0.0}, 124
    text, _session, tokens, _n_evt = parse_stream(p.stdout or "")
    return text, tokens, p.returncode


def evaluate(work, check, timeout):
    """Evaluator deterministik. Mengembalikan (exit, metric|None, tail)."""
    try:
        p = subprocess.run(check, shell=True, cwd=work, capture_output=True,
                           text=True, timeout=timeout)
        out = (p.stdout + p.stderr).strip()
        rc = p.returncode
    except subprocess.TimeoutExpired:
        return 124, None, "check timeout"
    metric = None
    last = out.splitlines()[-1] if out else ""
    m = re.search(r"([-+]?\d+(?:\.\d+)?)\s*$", last)
    if m:
        try:
            metric = float(m.group(1))
        except ValueError:
            pass
    return rc, metric, out[-500:]


def candidate_score(exit_code, metric, spec):
    """Skor bandingkan (lebih tinggi = lebih baik). Check gagal = 0.0."""
    if exit_code != 0:
        return 0.0
    metric_spec = spec.get("metric")
    if metric is None or not metric_spec:
        return 1.0  # fallback biner bila tidak ada metrik yang bisa diparse
    s = float(metric)
    if str(spec.get("direction", "max")).lower() == "min":
        s = -s
    return s


def build_prompt(spec, r, k, guidance, drafts):
    constraints = spec.get("constraints") or []
    bullets = "\n".join(f"- {c}" for c in constraints) or "-"
    return f"""You are generating one candidate for a bounded program-search task.

OBJECTIVE
{spec['objective']}

CONSTRAINTS
{bullets}

GUIDANCE FROM PREVIOUS ROUND
{guidance or '(none)'}

DRAFT VARIATION #{k}: {VARIATIONS[(r + k) % len(VARIATIONS)]}

RULES
- Put your solution as files in the current directory.
- Reply with one short summary line of what you produced.
(round {r}, {drafts} drafts this round, drafts are independent)
"""


def dedupe(cands):
    """Hapus duplikat hash, pertahankan urutan pertama kali muncul."""
    seen = set()
    out = []
    for c in cands:
        if c["hash"] in seen:
            continue
        seen.add(c["hash"])
        out.append(c)
    return out


def novelty_pick(cands, chosen_texts):
    """Farthest-point: maksimalkan min (1 - Jaccard) ke chosen; tie -> skor, draft."""
    chosen_words = [words(t) for t in chosen_texts]
    best, best_key = None, None
    for c in cands:
        w = words(c["text"])
        if chosen_words:
            dist = min(1 - len(w & cw) / max(1, len(w | cw)) for cw in chosen_words)
        else:
            dist = 1.0
        key = (round(dist, 3), c["score"], -c["draft"])
        if best_key is None or key > best_key:
            best, best_key = c, key
    return best


def build_guidance(spec, state, cands, chosen_texts):
    """Guidance kaya tapi hemat: best + paling berbeda + dead-end, dibatasi panjang."""
    parts = []
    parents = str(spec.get("parents", "elite")).lower()
    best = state.get("best")
    if parents == "elite" and best:
        parts.append(
            f"BEST (round {best['round']} d{best['draft']}, score {best['score']}): "
            f"{best.get('text', '')[:400]}")
    if chosen_texts:
        diverse = novelty_pick(cands, chosen_texts)
        parts.append(f"BERBEDA (d{diverse['draft']}): {diverse['text'][:300]}")
    des = [f"d{c['draft']} exit={c['exit']}: {c['check_tail'][:100]}"
           for c in cands if c["exit"] != 0]
    if des:
        parts.append("DEAD-ENDS: " + " || ".join(des))
    return " | ".join(parts)[:GUIDANCE_MAX_CHARS]


def tokens_used(tok):
    return sum(int(tok.get(k, 0) or 0) for k in TOKEN_KEYS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec_dir")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    spec_dir = Path(args.spec_dir).resolve()
    spec = load_json(spec_dir / "evolve.json", None)
    if not spec or not spec.get("objective"):
        sys.exit("evolve.py: need spec_dir/evolve.json with objective")
    rounds = max(1, int(spec.get("rounds", 3)))
    check = spec.get("check") or (
        f"bash {spec_dir / 'check.sh'}" if (spec_dir / "check.sh").exists() else "true")
    timeout = float(spec.get("timeout", 120))
    patience = spec.get("rounds_patience", DEFAULT_PATIENCE)
    try:
        patience = int(patience)
    except (TypeError, ValueError):
        patience = DEFAULT_PATIENCE
    tokens_budget = spec.get("tokens")
    if tokens_budget is not None:
        try:
            tokens_budget = int(tokens_budget)
        except (TypeError, ValueError):
            tokens_budget = None

    state = load_json(spec_dir / "state.json", None) or {
        "round": 0, "drafts": max(DRAFTS_MIN, min(DRAFTS_MAX, int(spec.get("drafts", 2)))),
        "best_score": None, "best": None, "chosen": [], "guidance": "",
        "tuning": [], "tokens_used": 0, "rounds_since_improvement": 0, "stop_reason": None,
    }
    archive = spec_dir / "archive.jsonl"

    base = [OPENCODE, "run", "--standalone", "--format", "json",
            "--title", f"evolve-{spec.get('id', spec_dir.name)}"]
    if spec.get("agent"):
        base += ["--agent", spec["agent"]]
    if spec.get("model"):
        base += ["--model", spec["model"]]
    elif DEFAULT_MODEL:
        base += ["--model", DEFAULT_MODEL]

    while state["round"] < rounds:
        # Early stop: tidak ada perbaikan skor selama `patience` putar.
        if patience > 0 and state["rounds_since_improvement"] >= patience:
            state["stop_reason"] = "patience"
            break
        # Plafon token total sebelum memulai putar baru.
        if tokens_budget is not None and state["tokens_used"] >= tokens_budget:
            state["stop_reason"] = "tokens"
            break

        state["round"] += 1
        r = state["round"]
        n = state["drafts"]

        def make(k):
            work = spec_dir / "candidates" / f"r{r}d{k}" / "work"
            work.mkdir(parents=True, exist_ok=True)
            t0 = time.time()
            text, toks, rc = call_opencode(
                base + [build_prompt(spec, r, k, state["guidance"], n)],
                work, timeout)
            exit_code, metric, ctail = evaluate(work, check, timeout)
            return {"round": r, "draft": k, "text": text, "tokens": toks,
                    "exit": exit_code, "metric": metric, "check_tail": ctail,
                    "score": candidate_score(exit_code, metric, spec),
                    "hash": sha16(text + ctail), "secs": round(time.time() - t0, 1)}

        with ThreadPoolExecutor(max_workers=n) as ex:
            raw = list(ex.map(make, range(1, n + 1)))
        for c in raw:
            state["tokens_used"] += tokens_used(c["tokens"])

        cands = dedupe(raw)
        chosen = novelty_pick(cands, [c["text"] for c in state["chosen"]])
        best_round = max(cands, key=lambda c: c["score"])

        # Satu pemanggil summarizer -> guidance untuk putar berikutnya.
        swork = spec_dir / "candidates" / f"r{r}sum" / "work"
        swork.mkdir(parents=True, exist_ok=True)
        guidance = build_guidance(spec, state, cands, [c["text"] for c in state["chosen"]])
        stext, stoks, _src = call_opencode(base + [
            f"Summarize guidance for the next round (max {GUIDANCE_MAX_CHARS} chars, one short paragraph). "
            f"OBJECTIVE: {spec['objective']}\n"
            f"INPUTS:\n{guidance}\n"
            f"Output only the guidance text."], swork, timeout)
        state["tokens_used"] += tokens_used(stoks)
        guidance = stext.strip()[:GUIDANCE_MAX_CHARS] or "keep iterating"

        with open(archive, "a") as f:
            for c in cands:
                f.write(json.dumps({"type": "candidate", "ts": int(time.time()),
                                    "round": r, "draft": c["draft"], "hash": c["hash"],
                                    "exit": c["exit"], "metric": c["metric"],
                                    "score": c["score"], "tokens": c["tokens"],
                                    "secs": c["secs"]}) + "\n")
            f.write(json.dumps({"type": "round", "ts": int(time.time()), "round": r,
                                "drafts": n, "total": len(raw), "unique": len(cands),
                                "chosen_draft": chosen["draft"],
                                "chosen_hash": chosen["hash"],
                                "best_round_score": best_round["score"],
                                "best_round_draft": best_round["draft"],
                                "best_score": state["best_score"],
                                "guidance": guidance,
                                "summarizer_tokens": stoks,
                                "stop_reason": state["stop_reason"]}) + "\n")

        # Sesuaikan SATU parameter per putar: drafts +/-1 driven by perbaikan skor.
        old = state["drafts"]
        improved = state["best_score"] is None or best_round["score"] > state["best_score"]
        new = min(DRAFTS_MAX, old + 1) if improved else max(DRAFTS_MIN, old - 1)
        state["tuning"].append({"round": r, "param": "drafts", "old": old, "new": new,
                                "reason": "score improved" if improved
                                else "score flat/worse"})
        state["tuning"] = state["tuning"][-50:]
        state["drafts"] = new
        if improved:
            state["rounds_since_improvement"] = 0
        else:
            state["rounds_since_improvement"] += 1
        if state["best"] is None or best_round["score"] > state["best"]["score"]:
            state["best"] = {"round": r, "draft": best_round["draft"],
                             "score": best_round["score"],
                             "metric": best_round["metric"],
                             "hash": best_round["hash"],
                             "text": best_round["text"][:500]}
        state["best_score"] = state["best"]["score"]
        state["chosen"].append({"round": r, "draft": chosen["draft"],
                                "hash": chosen["hash"], "text": chosen["text"][:500]})
        state["chosen"] = state["chosen"][-10:]
        state["guidance"] = guidance
        save_json(spec_dir / "state.json", state)
        if not args.json:
            print(f"[round {r}] {n} drafts ({len(cands)} unique), chosen d{chosen['draft']} "
                  f"(score {chosen['score']}, exit {chosen['exit']}), "
                  f"best d{best_round['draft']} (score {best_round['score']}), "
                  f"tuned drafts {old}->{new}")

    if state["stop_reason"] is None:
        state["stop_reason"] = "complete"
    save_json(spec_dir / "state.json", state)

    result = {"final_rounds": state["round"], "best_score": state["best_score"],
              "best": state["best"], "drafts_now": state["drafts"],
              "tokens_used": state["tokens_used"], "stop_reason": state["stop_reason"],
              "tuning": state["tuning"][-5:]}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
