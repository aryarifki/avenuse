# Laporan Tindak Lanjut Fase 2 — #1 s.d. #6

Tanggal: 2026-12-29. Semua dikerjakan berurutan. Model live: `min` via `/root/.opencode/bin/opencode`.

## #1 Prompt hygiene (`run.py`)
- Prompt menyebut `checks.sh` ada di `../checks.sh`, harness-owned, otomatis dijalankan setelah reply; boleh dibaca, tidak boleh dibuat/diedit/dijalankan.
- Larangan eksplisit mencari/scan di luar cwd (`find /`, listing rekursif `..`/`/`).
- Test: `PromptTests.test_prompt_states_check_location_and_forbids_outside_search`.

## #2 Deadline total + budget waktu (`run.py`)
- State baru: `started_at`, `deadline_at`, `stop_reason`.
- `budget.total_minutes` (fallback ke `budget.minutes`) menentukan deadline total; timeout per-turn di-cap oleh sisa deadline.
- Saat deadline lewat: status `budget`, `stop_reason=time_budget_exceeded`, event `stop` dengan `elapsed_secs`. Batas attempts/tokens/stall juga mencatat `stop_reason` + event `stop`.
- Test: `test_total_deadline_stops_before_agent_call`, assertion field baru di test turn ambigu.

## #3 Uji konkurensi `effect.py`
- Test 4 proses paralel dengan key sama: tepat 1 eksekusi side effect, 3 replay `confirmed`, ledger `attempts=1`.
- `effect.py` tidak perlu diubah; lock ledger men-serialisasi caller sehingga aman (tradeoff: caller lain menunggu selama command berjalan).

## #4 Regresi live + lost reply tanpa buang stdout
Task contoh dijalankan dari salinan fresh di `/tmp/phase3-regression/` (task.json + checks.sh asli, work kosong; task asli tidak diubah).

| Task | Attempt | Tokens | Waktu | Hasil |
|---|---|---|---|---|
| example | 1 | 10.957 (input 3.195, output 255, reasoning 83, cache_read 7.424) | 9,4 dtk | success |
| example2 | 1 | 10.977 (input 3.209, output 287, reasoning 57, cache_read 7.424) | 8,8 dtk | success |

Agent tidak lagi menjalankan `checks.sh` manual atau mencari di luar `work/`.

Skenario lost reply (`/tmp/phase3-regression/lost_reply`): wrapper menjalankan opencode asli tanpa membuang stdout, lalu menghapus `out.txt` dan exit 3 pada attempt 1.
- Attempt 1: `rc=3`, `outcome=outcome_unknown`, session dan token tetap terbaca (11.127 token), check gagal.
- Recovery jalan, check tetap gagal.
- Attempt 2: sesi sama dilanjutkan, `rc=0`, token 10.972, check lolos → success. Total 22.099 token, 16 dtk.

## #5 Ringkasan task (`report.py`)
- `python3 report.py <task_dir>` (atau `--json`) membaca `state.json`, `events.jsonl`, `effects.json`.
- Menampilkan status, stop_reason, attempt, elapsed, deadline, token total+breakdown, jumlah timeout, daftar turn, recovery, effect, pending effect. Tahan terhadap event/state lama atau hilang.
- Test: `tests/test_report.py` (3 test).

## #6 Retensi log (`run.py`)
- `prune_logs()` dijalankan setelah tiap turn; tidak pernah menyentuh `events.jsonl`.
- Default: simpan 20 turn terakhir (`logs/turn-*`), 50 effect log terakhir (`effect_logs/*`), total maksimum 32 MB.
- Opsi per task:
  ```json
  "retention": {"keep_turns": 20, "keep_effect_logs": 50, "max_mb": 32}
  ```
- Test: prune berdasarkan jumlah, batas `max_mb` (selalu simpan file terbaru), dan integrasi harness dengan `keep_turns=1`.

## Verifikasi akhir
- `python3 -m py_compile run.py effect.py report.py tests/test_phase2.py tests/test_report.py` → OK.
- `python3 -m unittest discover -s tests -v` → **18 test PASS**.
- `python3 report.py tasks/example` pada state lama → kompatibel (`elapsed_secs=None`).
- `python3 run.py tasks/example` → `already success` (state lama tetap valid).
