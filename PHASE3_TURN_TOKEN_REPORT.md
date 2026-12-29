# Phase 3 lanjutan — Budget token per-turn

Tanggal: 2026-12-29. Implementasi: `run.py`, test `tests/test_policy.py`.

## Perubahan
- Opsi budget baru `turn_tokens` (integer) di `task.json`. Batasi token yang dihabiskan dalam SATU turn.
- Saat `turn_tokens` diatur, setelah setiap turn hitung `turn_total = input + output + reasoning + cache_read + cache_write` dari step_finish turn itu.
- Jika `turn_total > turn_tokens`:
  - task dihentikan dengan `status=budget`, `stop_reason=turn_token_budget_exceeded`.
  - check `checks.sh` tidak dijalankan/dipercaya (`check_exit=null`).
  - event `turn` dengan `outcome=turn_token_budget_exceeded` + `record_stop` dicatat.
  - exit code 1.
  - Tidak terpengaruh apakah checks.sh akan lolos; overshoot dicegat sebelum check.
- Jika `turn_tokens` tidak diatur (None): perilaku sama seperti sebelumnya (hanya budget `tokens` total antar-attempt yang dicek).
- Task normal dengan turn di bawah batas tetap lolos seperti biasa.

## Contoh config
```json
"budget": {"attempts": 4, "tokens": 40000, "turn_tokens": 8000, "stall": 2, "minutes": 10}
```

## Bukti verifikasi
- `python3 -m py_compile run.py effect.py enforce.py report.py manage.py tests/*.py` → OK.
- `python3 -m unittest discover -s tests -v` → **40 test PASS** (2 test baru turn token: overshoot dihentikan sebagai budget, di-bawah-batas tetap success).
- Live regression salinan fresh `/tmp/phase3-turntoken-regression/`:

| Task | Attempt | Tokens | Waktu | Hasil |
|---|---|---|---|---|
| example | 1 | 12.220 | ~9 dtk | success |
| example2 | 1 | 16.727 | ~9 dtk | success |

- Unit test `big_turn` (input 99.999 token) dengan `turn_tokens=100` → `status=budget`, `stop_reason=turn_token_budget_exceeded`, attempt 1, `check_exit=null`.

## Batas yang jujur
Token hanya bisa dihitung setelah turn selesai (dari step_finish opencode), karena tidak ada streaming token per-detik dari opencode di harness ini. Artinya overshoot terdeteksi saat turn selesai, bukan di tengah turn. Untuk pencegahan di tengah turn diperlukan sink token streaming dari opencode.
