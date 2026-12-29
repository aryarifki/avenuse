# Phase 3 — Queue / CLI multi-task (`manage.py`)

Tanggal: 2026-12-29. File baru: `manage.py`, test `tests/test_manage.py`.

## Perintah
```bash
python3 manage.py list   [--tasks-dir DIR] [--json]
python3 manage.py status [TASK ...] [--tasks-dir DIR] [--json]
python3 manage.py run    [TASK ...] [--tasks-dir DIR] [--json]
python3 manage.py reset  [TASK ...] [--all] [--logs] [--tasks-dir DIR] [--json]
```
Default `--tasks-dir` = `tasks/` di samping `manage.py`. `TASK` boleh nama di bawah `tasks/` atau path direktori task.

## Perilaku
- `list`: tabel `name/status/attempts/tokens/stop_reason` + agregat di JSON.
- `status`: laporan per task via `report.py` + ringkasan agregat (by_status, by_stop_reason, attempts, total token + breakdown, cost, timeout, pending effects, elapsed).
- `run`: antrean sekuensial memanggil `run.py` per task; tanpa argumen hanya menjalankan task yang statusnya bukan `success`; tetap lanjut ke task berikutnya bila satu gagal; exit 1 bila ada `rc != 0`; JSON berisi hasil per task + agregat + `run_failures`.
- `reset`: menghapus `state.json`, `events.jsonl`, `effects.json`, `effects.lock`, `policy_violations.jsonl`; `--logs` juga menghapus `logs/` dan `effect_logs/`; `work/` tidak disentuh. Butuh `TASK ...` atau `--all`.
- `run.py --reset` diselaraskan ikut menghapus `policy_violations.jsonl`.

## Verifikasi
- `python3 -m py_compile run.py effect.py enforce.py report.py manage.py tests/*.py` → OK.
- `python3 -m unittest discover -s tests -v` → **38 test PASS** (5 test `manage.py`: list/status agregat JSON, run queue default non-success, reset + --logs menjaga work, reset butuh target/--all, task tidak dikenal).
- Smoke pada task asli: `python3 manage.py list` dan `python3 manage.py status --json` membaca `tasks/example` dan `tasks/example2` (`by_status: success=2`).
