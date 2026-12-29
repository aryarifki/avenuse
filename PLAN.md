# PLAN — Harness pribadi untuk OpenCode (project /root/harness)

Tanggal: 29 Des 2026. Repo project: `/root/harness` (tidak ada `/harness`; gunakan `/root/harness`).

## 1. Sumber bacaan (dibaca, diverifikasi sejumlah atas)

**X / article — bubbubbdex, "Harness, Memory, Loops & Graphs: The Architecture of Reliable AI Agents" (6 Des 2026)**
- Confirmed via `api.fxtwitter.com` + `api.vxtwitter.com` status `2129596721445454323`; artikel lengkap di `x.com/i/article/2129562293901889536`.
- 11 pelajaran: (1) contract bisa dievaluasi; (2) harness = runtime (tool result terstruktur, log terpisah, izin di runtime bukan instruksi); (3) pisahkan context / memory / task state / event history; (4) loop berdasar bukti (`Produce → Check → Interpret failure → Correct → Check again`), stop: success / budget / stall; (5) graph hanya untuk unit independen, cek dependensi data + side effect; (6) return unit gagal saja; (7) recovery = reconciliation (`Planned → Submitted → Confirmed / outcome_unknown`, jangan retry buta); (8) verifikasi independen, verdict terikat hash artefak; (9) keputusan manusia hanya di batas otoritas/risk; (10) learning loop dari runs gagal; (11) smallest complete system dulu.

**arXiv:2611.08483v1 — SwarmEvolve (Jiang & Karniadakis, 5 Nov 2026)**
- Confirmed via `arxiv.org/abs/2611.08483` + HTML. Latent reasoning (hidden state diumpan balik sebagai input, tanpa decode teks), komunikasi lewat KV cache (gabung KV antar agent, key digeser RoPE), novelty filter (farthest-point cosine pada mean hidden state), arsip + evaluator deterministik, parameter tuning (8 edit angka/round).
- Hasil: 21 masalah, Qwen3 8B 1 GPU; median 3–8 menit capai skor yang butuh 60 menit di framework lain; beberapa kalahkan AlphaEvolve. Kode: `github.com/Qile-J/SwarmEvolve`.
- **Tidak bisa diterapkan langsung ke sini**: butuh open-weights + akses GPU + kontrol KV cache. Lingkungan ini: RAM 4 GB, tidak ada `nvidia-smi`, model lewat API 9router (tidak expose KV cache).
- **Yang diadopsi (versi teks)**: shared-prefix / prefix cache (hemat input token), fan-out draft murah → pilih yang paling berbeda → 1 summarizer → evaluator deterministik → arsip, parameter tuning satu angka/round. Hanya untuk task "program search"; untuk kerja biasa over-engineering.

## 2. Tujuan & non-tujuan

**Tujuan:** harness pribadi di atas `opencode` yang menjalankan tugas terkontrak, terukur, dapat dipulihkan, dan hemat token. Tanpa plafon tetap per task; plafond = budget + verifikasi.

**Non-tujuan (tidak dijanjikan):** "kapabilitas tak terbatas" (tidak ada), latent-space swarm asli (butuh GPU/open weights), workflow engine durabel penuh dengan banyak layanan (tambah kalau ada gangguan nyata).

## 3. Arsitektur (11 pelajaran article)

| Komponen | Tanggung jawab |
|---|---|
| Contract | `task.json`: objective, constraints, acceptance, budget, delivery |
| Harness | `run.py`: runtime, tool delivery, boundaries, catatan, ekspos hasil |
| Memory & state | `state.json`: confirmed / rejected / next / unverified (scope, provenance, kadaluarsa) |
| Event history | `events.jsonl`: apa yang terjadi per turn (append-only) |
| Loops | produce → check → interpret failure → correct → check again; stop success/budget/stall |
| Graphs | hanya jika unit independen; cek side effect sebelum paralel |
| Recovery | `effect.py`: idempotency ledger + reconcile (`confirmed_by=reconcile`, jangan replay) |
| Verifikasi | `checks.sh` milik harness (agent tidak boleh edit), verdict terikat hash artefak |
| Learning | `report.py` + evaluasi runs; ubah satu hal, uji, adopt atau buang |
| Smallest system | 1 agent, 1 loop, 1 perintah verifikasi, 1 artefak terkirim |

## 4. Komponen kode

- `run.py` — loop utama: prompt dari task.json + state.json, `opencode run --standalone --format json --session <id> --agent min`, parse `step_finish` untuk token/sesi/biaya, jalankan `checks.sh`, catat `events.jsonl`, update `state.json`, prune log. Status: success / budget / stall.
- `effect.py` — idempotency ledger (`effects.json`) + reconcile untuk aksi ber-efek luar (exit 0 = sudah ada, 3 = belum ada, * = outcome_unknown jangan retry). File output penuh di `effect_logs/`.
- `enforce.py` — policy guard (blocked tools: curl/wget/git/ssh/apt/…); direct invoke diblokir atau di-log (mode audit).
- `manage.py` — antrian multi-task: list / status / run (`--parallel N`) / reset. Paralel aman selama task cuma nulis di dir task sendiri.
- `report.py` — ringkasan task dari state/events/effects; `--json` untuk integrasi.
- `bench.py` — benchmark harness vs baseline opencode langsung.
- `evolve.py` — program search versi teks SwarmEvolve v2 (fase 7.3): loop round (fan-out draft paralel, prefiks prompt sama → cache-friendly → check deterministik → dedupe hash → dual pick `chosen` farthest-point/guidance dan `best` skor tertinggi → 1 summarizer → `archive.jsonl` append-only → 1 parameter `drafts` disetel per round). Spec: `SPEC_DIR/evolve.json` (objective wajib; `metric`+`direction` opsional untuk skor kontinu, fallback biner; `tokens` budget total + `rounds_patience` early stop); check jalan dengan cwd = work kandidat. Hanya untuk task "program search"; untuk kerja biasa over-engineering.
- `learn.py` — learning loop dari runs gagal: `report` memindai task non-success, klasifikasi `stop_reason`/status, usulkan satu perubahan parameter; `experiment TASK` salin fresh task (tanpa state/events/logs, work ikut), ubah satu parameter, jalankan `run.py`, lalu `adopted` (ubah asli + mirror hasil sukses, snapshot kegagalan lama) atau `rejected` (asli tidak disentuh); ledger append-only `lessons.jsonl`; kegagalan contract/policy/stall = manual.
- `tests/` — 58 test PASS (`python3 -m unittest discover -s tests -v`): 47 lama + 4 bench (7.0) + 2 7.1 + 5 7.3.
- `.config/opencode/agents/min.md` — agent minimal: system prompt 2 baris, `*` deny, allow hanya read/edit/shell/glob/grep (skill/subagent/web/image dicekal). Dipakai via `"agent": "min"` di task.json.

## 5. Status fase

| Fase | Isi | Status |
|---|---|---|
| 0 | Kontrak (`task.json` + `checks.sh`) | Selesai |
| 1 | Harness inti (loop + verifikasi + state + events) | Selesai |
| 2 | Recovery `outcome_unknown` + idempotency (`effect.py`, reconcile) | Selesai (live tested) |
| 3 | Policy (`enforce.py`), deadline total, budget per-turn (`turn_tokens`), report, bench, tests 40 PASS | Selesai |
| 4 | Graph paralel (khusus unit independen) | Selesai: `manage.py run --parallel N`; tiap task = unit independen (dir + effect ledger sendiri). Batas: belum ada graph unit dalam satu task |
| 5 | SwarmEvolve versi teks (program search) | Selesai: `evolve.py`; fan-out draft murah (prefiks prompt sama, cache-friendly) → evaluator deterministik → novelty pick farthest-point → 1 summarizer → archive append-only → 1 parameter (`drafts`) disetel per round |
| 6 | Learning loop dari runs gagal | Selesai: `learn.py report` (klasifikasi + 1 usulan) dan `experiment TASK` (salin fresh → ubah 1 parameter → `run.py` → adopt/buang → `lessons.jsonl`); manual untuk contract/policy/stall. Live verified §6 |
| 7 | Performa, efektivitas, kreativitas | Selesai: 7.1 streaming `turn_tokens` + preflight (`run.py`); 7.2 blok `PREVIOUS ATTEMPT` + RULES-before-STATE di `build_prompt` (LULUS gate model `gemini-kerja`, dipertahankan); 7.3 `evolve.py` v2 (skor kontinu `metric`/`direction`, dual pick `chosen`/`best`, dedupe hash, guidance hemat, plafon `tokens` + early stop `patience`, uji fake-opencode + demo live `eval-metric-product` best 2500 @58073 token); 7.4 laporan ini. Detail `PHASE7_PLAN.md`, `PHASE7_GATE0_HANDOFF.md`, `PHASE7_REPORT.md`. |

## 6. Angka nyata (ukur, bukan perkiraan)

- 1 turn default `say ok`: input 8.592 token. Agent `min`: 2.771 token.
- Harness + `min`, task example: input 4.154, total 16.872 (cache_read 12.288), success attempt 1. Sebelum `min`: input ~41k, total ~47k. Target prompt segar <13k tercapai (~4k).
- Task nyata `tes-pertama` (29 Des, verified §7): success attempt 1, input 4.380, total 14.259 (cache_read 9.216), 16,8 dtk, `work/report.txt` = `hasil=42`. Run sebelumnya (sebelum restart server) timeout rc=124 657 dtk output kosong → recovery reconcile jalan, lalu stop `time_budget_exceeded`; restart berikutnya sukses. Bukti kecil recovery + deadline bekerja.
- Antrean multi-task (29 Des, verified §7): `manage.py reset tes-pertama example` lalu `manage.py run` → 2 task sequential, keduanya success attempt 1 (example 8.868 token/13 dtk, tes-pertama 13.259 token/16 dtk, total 22.127 token, 0 failure). `example2` (sudah success) dilewati otomatis.
- Paralel (29 Des, verified): `manage.py run example example2 --parallel 2` → 2 task success attempt 1, total 26.451 token, wall 12 dtk vs jumlah elapsed 24 dtk (overlap nyata; sequential ≈24 dtk). Test fake-opencode 3 task paralel < 1 dtk wall.
- Evolve live (29 Des, verified): `python3 evolve.py evolve-demo` (task: cetak 5 bilangan prima pertama) → 2 round, 5 draft (2 lalu 3 setelah tuning naik), 5/5 lolos check, total 100.036 token (draft 70.126 + summarizer 29.910), 83 dtk. Terlihat: tuning `drafts` 2→3 (score improve) lalu 3→2 (flat); chosen beda per round (novelty pick jalan).
- Evolve v2 live (29 Des, verified fase 7.3): `python3 evolve.py eval_tasks/eval-metric-product --json` (metrik `last_number`/`max`, 1 round, 2 draft) → `best_score=2500.0` (50×50, produk maksimum untuk a+b=100), `tokens_used=58073`, `stop_reason=complete`, kandidat 2/2 lolos check. Bukti: `state.json`, `archive.jsonl`; artefak demo dibersihkan sesudahnya.
- Fase 7.1/7.2 live (29 Des, verified `PHASE7_REPORT.md` §2/§6): `bench.py eval_tasks --runs 3 --out bench_results/phase7_2_gemini.json` model `gemini-kerja` → harness vs baseline opencode langsung pass@1 0.9333 vs 0.9333, median token 13970 vs 41730, token/sukses 15390 vs 41613, median elapsed 10.27 vs 11.78 dtk.
- Laporan konsumsi token lengkap: `PHASE5_TOKEN_REPORT.md` (task harness ~13 rb/task; evolve ~12–17 rb/panggilan; formula biaya + cek aturan AGENTS.md).
- Learning loop live (29 Des, verified di `/tmp/phase6-live`, opencode `min`): task `learn-live` sengaja `turn_tokens=1000` → run 1 `turn_token_budget_exceeded` attempt 1, total 14.731 token; `learn.py report` usul `budget.turn_tokens 1000 -> 29462`; `learn.py experiment` salin fresh → trial success attempt 1, 14.606 token, 12,5 dtk → **adopted**: task.json asli `turn_tokens=29462`, state asli success, `lessons.jsonl` 1 record, `original_failed/` tersimpan. Detail: `PHASE6_REPORT.md`.
- `checks.sh` exit 0 → status success; exit != 0 → coba lagi hingga budget/stall.
- Bench harness vs baseline (3 task, 2 run): success rate 100% keduanya; token overlap, tidak ada perbedaan konsisten yang berarti; harness cenderung lebih cepat (variansi tinggi).
- `python3 -m py_compile *.py` OK; `unittest discover -s tests -v` → 58 test PASS (fase 7 selesai: 47 lama + 4 bench + 2 7.1 + 5 7.3).

## 7. Cara pakai (langkah berikutnya <2 menit) — verified 29 Des 2026 via `tasks/tes-pertama`

```bash
cd /root/harness
# 1. Buat task baru: salin contoh
cp -r tasks/example tasks/tes-pertama
# 2. Edit tasks/tes-pertama/task.json (objective, acceptance, budget)
# 3. Buat tasks/tes-pertama/checks.sh (perintah cek, milik harness)
# 4. Jalankan
python3 run.py tasks/tes-pertama          # --reset untuk ulang dari awal
# 5. Lihat hasil
python3 report.py tasks/tes-pertama      # atau --json
# 6. Banyak task independen: jalankan paralel
python3 manage.py run --parallel 2
# 7. Program search (SwarmEvolve v2): buat SPEC_DIR/evolve.json lalu
python3 evolve.py SPEC_DIR                    # --json untuk output mesin
# 8. Learning loop dari runs gagal (fase 6):
python3 learn.py report                      # klasifikasi + usulan 1 perubahan
python3 learn.py experiment <task> --json    # trial di learn_trials/, adopt/buang → lessons.jsonl
# 9. Benchmark multi-run harness vs baseline opencode langsung (fase 7.0):
python3 bench.py eval_tasks --runs 3 --json --out bench_results/foo.json
python3 bench.py --compare bench_results/old.json bench_results/foo.json --json
```

File evolve `evolve.json` (v2, semua opsional kecuali `objective`):
```json
{
  "id": "my-search",
  "objective": "...",
  "constraints": ["stdlib only"],
  "check": "bash ../../../checks.sh",
  "metric": "last_number",
  "direction": "max",
  "drafts": 2, "rounds": 3,
  "tokens": 50000, "rounds_patience": 2,
  "timeout": 60
}
```
Tanpa `metric`: skor fallback biner (check lolos = 1.0). `tokens` = plafon total; `rounds_patience` = early stop bila skor tidak naik N putar.

File task `task.json` minimal:
```json
{
  "id": "tes-pertama",
  "objective": "...",
  "constraints": ["Hanya edit di work/"],
  "acceptance": ["checks.sh exit 0"],
  "agent": "min",
  "budget": {"attempts": 4, "tokens": 40000, "turn_tokens": 8000, "stall": 2, "minutes": 10},
  "delivery": "work/hasil.txt"
}
```

## 8. Catatan jujur (limitasi)

- Token dihitung setelah turn selesai (dari `step_finish` opencode), tidak ada streaming per-detik → overshoot `turn_tokens` terdeteksi pas turn selesai, bukan di tengah.
- Evolve v2: demo live satu spesifikasi/satu model, bukan uji statistik; belum ada perbandingan terkontrol `drafts`/`rounds_patience` antar spesifikasi.
- `cache_read` ratio harness validasi 7.2 = 0.3538 (masih di bawah ambang 80% sesi panjang); prefix cache belum tentu hops per provider.
- Tidak ada `nvidia-smi`, RAM 4 GB, tidak ada swap; jangan buat swapfile.
- Model lewat API 9router; variansi token/waktu antar run tinggi (butuh ≥10 run + uji statistik untuk klaim signifikansi).
- "Tak terbatas" tidak ada; plafond = budget + verifikasi.
- Fase 6 membatasi cakupan ke task runs (`tasks/`), belum menganalisis archive evolve; trial selalu rerun fresh (biaya token satu task penuh) dan hanya mengubah satu parameter budget/hasil deterministik (attempts/tokens/turn_tokens/total_minutes/minutes); contract/policy/stall sengaja manual (butuh keputusan manusia).
