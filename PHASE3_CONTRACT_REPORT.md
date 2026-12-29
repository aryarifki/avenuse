# Phase 3 — Integritas Kontrak & Enforcement

Tanggal: 2026-12-29. Implementasi di `run.py`, test di `tests/test_phase3.py`.

## Perubahan
- State baru `contract`: hash SHA-256 `checks.sh` (`checks_sha256`) dan `task.json` (`task_sha256`) disimpan saat task pertama dimulai (`ensure_contract`).
- Verifikasi teknis (`verify_contract`) dijalankan:
  - saat startup,
  - sebelum setiap turn,
  - sesudah setiap turn (dengan snapshot `checks.sh`, `task.json`, `state.json`, `events.jsonl` sebelum turn),
  - sebelum recovery menjalankan check.
- Pelanggaran apa pun menghentikan task dengan `status=contract_violation`, exit code 1, check tidak dijalankan/dipercaya (`check_exit=null`), dan event `contract_violation` + `stop` dicatat.
- Terdeteksi: perubahan `checks.sh`/`task.json`, pembuatan `work/checks.sh` palsu, serta perubahan `state.json`/`events.jsonl` selama turn.
- Prompt menambahkan peringatan eksplisit bahwa file harness-owned tidak boleh diubah.
- Task normal tetap menyimpan hash kontrak dan berjalan seperti sebelumnya.

## Bukti verifikasi
- `python3 -m py_compile run.py effect.py report.py tests/test_phase2.py tests/test_phase3.py tests/test_report.py` → OK.
- `python3 -m unittest discover -s tests -v` → **24 test PASS** (6 test baru Phase 3: normal+hash, tamper checks.sh, tamper task.json, fake work/checks.sh, tamper state.json, pre-turn tamper tanpa memanggil agent).
- Live regression dari salinan fresh `/tmp/phase3-contract-regression/` (task asli tidak diubah, work kosong):

| Task | Attempt | Tokens | Waktu | Hasil |
|---|---|---|---|---|
| example | 1 | 10.788 | 9,0 dtk | success |
| example2 | 1 | 14.231 | 12,0 dtk | success |

- `state.json` hasil live regression menyimpan `contract.checks_sha256` dan `contract.task_sha256`.
