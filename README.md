# Harness pribadi untuk OpenCode

Project di `/root/harness` (tidak ada git repo). Dokumentasi rinci: `PLAN.md`, `PHASE7_PLAN.md`, `PHASE7_GATE0_HANDOFF.md`, `PHASE7_REPORT.md`. Bahasa Indonesia.

## Komponen
- `run.py` — loop tugas terkontrak (prompt, `step_finish` token, `checks.sh`, `state.json`, `events.jsonl`, prune log).
- `effect.py` — idempotency ledger + reconcile untuk aksi luar.
- `enforce.py` — policy guard (blocked tools).
- `manage.py` — antrian multi-task (`list`/`status`/`run --parallel N`/`reset`).
- `report.py` — ringkasan task (`--json`).
- `bench.py` — benchmark harness vs baseline opencode langsung (`--runs N`, `--json`, `--out`, `--compare`).
- `evolve.py` — SwarmEvolve versi teks v2: program search, skor kontinu (`metric`/`direction`), dual pick `chosen`/`best`, dedupe, guidance hemat, plafon `tokens` + early stop `rounds_patience`.
- `learn.py` — learning loop dari runs gagal (`report`/`experiment`/`adopt`).
- `tests/` — 58 test PASS (`python3 -m unittest discover -s tests -v`).

## Cara pakai (<2 menit)
```bash
cd /root/harness
# 1. Salin contoh task, edisi task.json + buat checks.sh (milik harness)
cp -r tasks/example tasks/tes-pertama
# 2. Jalankan
python3 run.py tasks/tes-pertama          # --reset untuk ulang dari awal
python3 report.py tasks/tes-pertama      # atau --json
# 3. Beberapa task independen (paralel aman, tiap task dir sendiri)
python3 manage.py run --parallel 2
# 4. Program search (buat SPEC_DIR/evolve.json, lihat PLAN.md skema)
python3 evolve.py SPEC_DIR               # --json untuk output mesin
# 5. Learning loop dari runs gagal
python3 learn.py report
python3 learn.py experiment <task> --json
# 6. Benchmark multi-run harness vs baseline opencode langsung
python3 bench.py eval_tasks --runs 3 --json --out bench_results/foo.json
python3 bench.py --compare bench_results/old.json bench_results/foo.json --json
```

## File task `task.json` minimal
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

## Catatan jujur (limitasi)
- Token dihitung setelah turn selesai (`step_finish` opencode); overshoot `turn_tokens` terdeteksi pas turn selesai, bukan di tengah.
- Tidak ada `nvidia-smi`, RAM ~3,6 GB, tidak ada swap; jangan buat swapfile.
- Model lewat API 9router; variansi token/waktu tinggi (butuh ≥10 run + uji statistik untuk klaim signifikansi).
- "Tak terbatas" tidak ada; plafond = budget + verifikasi.
- Fase 6 cakupan task runs (`tasks/`), belum menganalisis archive evolve; trial selalu rerun fresh; contract/policy/stall manual (keputusan manusia).
- Fase 7 demo live satu spesifikasi/satu model; belum ada uji statistik antar spesifikasi evolve.

## Verifikasi
```bash
python3 -m py_compile *.py tests/*.py
python3 -m unittest discover -s tests -q   # 58 tests OK
```
Tidak ada `scripts/`; `bash -n scripts/*.sh` tidak relevan.
