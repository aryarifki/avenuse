# Laporan Fase 6 — Learning Loop dari Runs Gagal

Tanggal: 29 Des 2026. Status: **confirmed** (test + live run di `/tmp/phase6-live`).

## 1. Yang dibangun

File baru: `learn.py`, test baru: `tests/test_phase6.py` (4 test).

```bash
python3 learn.py report [TASK ...] [--tasks-dir DIR] [--ledger lessons.jsonl] [--json]
python3 learn.py experiment TASK [--tasks-dir DIR] [--ledger lessons.jsonl] \
                              [--trials-dir learn_trials] [--json]
```

- **`report`**: memindai task non-success (`state.json` + `events.jsonl`), mengklasifikasi akar kegagalan, dan mengusulkan **satu** perubahan deterministik:

  | Signature | Usulan satu perubahan |
  |---|---|
  | `attempts_exhausted` | `budget.attempts` +1 |
  | `token_budget_exceeded` | `budget.tokens` ×2 |
  | `turn_token_budget_exceeded` | `budget.turn_tokens` = max(×2, 2× token turn teramati) |
  | `time_budget_exceeded` | `budget.total_minutes` ×2; bila ada turn timeout → `budget.minutes` ×2 |
  | `contract_violation`, `policy_violation`, `stall_limit_reached` | **manual** (tidak ada perubahan otomatis; perlu keputusan manusia) |

  Ringkasan `by_signature` juga menghitung lesson `adopted`/`rejected` dari ledger.

- **`experiment TASK`**: hanya untuk failure dengan usulan otomatis.
  1. Salin task secara fresh ke `learn_trials/<nama>-<ts>/` — memakai `task.json`, `checks.sh`, dan `work/`; `state.json`, `events.jsonl`, `logs/`, `effect_logs/`, `effects*.json`, `policy_violations.jsonl` tidak disalin (mulai dari awal).
  2. Ubah **tepat satu** parameter di salinan.
  3. Jalankan `run.py` pada salinan.
  4. Trial `success` → **adopted**: task.json asli ikut diubah, hasil run sukses (state/events/work/logs) di-mirror ke task asli, kegagalan lama disimpan di `<trial>/original_failed/`.
     Trial gagal → **rejected**: task asli tidak disentuh; trial disimpan untuk inspeksi.
  5. Append satu record ke `lessons.jsonl`: failure, proposal (path/old/new), hasil trial (status, attempts, tokens, elapsed), outcome.

Exit code: `0` adopted, `1` rejected, `2` manual/skipped.

## 2. Verifikasi unit

- `python3 -m py_compile *.py tests/*.py` → OK.
- `python3 -m unittest discover -s tests -v` → **47 test PASS** (43 lama + 4 baru), termasuk:
  - klasifikasi semua signature + usulan satu parameter + manual reason;
  - experiment adopt: task.json asli berubah, state asli success attempt 1 (fresh, bukan lanjutan attempt 4), work ikut, snapshot `original_failed/` ada, ledger `adopted`;
  - experiment reject: task asli byte-identik (task.json & state.json), ledger `rejected`;
  - manual/skipped: exit 2, tidak membuat trial.

## 3. Live test (opencode `min`, `/tmp/phase6-live`)

Task `learn-live`: buat `work/note.txt` berisi `ok`; `budget`: attempts 2, tokens 40.000, **turn_tokens 1000**, minutes 2.

| Langkah | Hasil |
|---|---|
| `run.py` awal | status `budget`, stop `turn_token_budget_exceeded`, attempt 1, total **14.731** token (input 3.308, output 366, reasoning 305, cache_read 10.752) |
| `learn.py report` | signature `turn_token_budget_exceeded`; usul `budget.turn_tokens 1000 -> 29462` (= 2× token turn teramati) |
| `learn.py experiment learn-live` | trial fresh: status **success**, attempt 1, **14.606** token (input 3.684, output 283, reasoning 399, cache_read 10.240), 12,5 dtk → **adopted** |
| Sesudah adopt | `task.json` asli `turn_tokens=29462`; `state.json` asli `status=success`, attempt 1; `work/note.txt` ada; `lessons.jsonl` 1 record; `original_failed/` menyimpan state gagal lama |

`python3 learn.py report --tasks-dir /tmp/phase6-live/tasks --ledger /tmp/phase6-live/lessons.jsonl` sesudah adopt → `failures: 0`, `lessons_total: 1`, ringkasan `[turn_token_budget_exceeded] adopted=1 rejected=0`.

## 4. Batas jujur

- Cakupan baru task runs (`tasks/`), belum membaca archive `evolve.py`.
- Trial selalu rerun fresh → biaya token satu task penuh per eksperimen (live: 14.606 token).
- Hanya satu parameter deterministik dari tabel di atas; contract/policy/stall sengaja manual.
- Angka live satu sampel; variansi provider tetap tinggi seperti fase sebelumnya.
