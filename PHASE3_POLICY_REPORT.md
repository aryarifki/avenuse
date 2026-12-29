# Phase 3 lanjutan — Policy enforcement perintah network/effect langsung

Tanggal: 2026-12-29. Implementasi: `enforce.py` (baru), `run.py`, test `tests/test_policy.py`.

## Perubahan
- Per-turn shim dir berisi symlink ke `enforce.py` di-prepend ke `PATH` agent (dibersihkan setelah turn).
- Tool network/package langsung (`curl`, `wget`, `git` network subcommand, `ssh`, `scp`, `pip`, `npm`, `apt`, dll.) dicegat:
  - mode `enforce` (default): command diblokir exit 126, event `policy_violation` dicatat, task tetap lanjut dan bisa dikoreksi agent.
  - mode `strict`: setelah turn berhenti dengan `status=policy_violation`, check tidak dijalankan.
  - mode `audit`: command diizinkan tetapi tetap dicatat.
  - mode `off`: shim tidak dipasang.
- Perintah di dalam `effect.py` (`HARNESS_EFFECT_KEY` + ancestor process `effect.py`) diizinkan, sehingga idempotency wrapper tetap berfungsi.
- Env spoof `HARNESS_EFFECT_KEY` tanpa ancestor `effect.py` tetap diblokir.
- Shell shim mendeteksi pemanggilan absolute path tool terblokir (mis. `/usr/bin/curl`) dalam `bash -c`/`sh -c`.
- Config per task:
  ```json
  "policy": {"mode": "enforce", "blocked_tools": ["curl", "wget"]}
  ```
- Prompt menambahkan peringatan bahwa direct network tools diblokir dan hanya boleh lewat `effect.py`.
- Log violation: `policy_violations.jsonl`; offset dibaca per turn dan event `policy_violation` ditambahkan ke `events.jsonl`.

## Batas yang diketahui (jujur)
Ini policy/audit ringan berbasis PATH shim + inspeksi shell, bukan sandbox kernel:
- Pemanggilan absolute path dari script non-shell (mis. Python `subprocess.run(["/usr/bin/curl"])`) atau raw socket/urllib belum tercegat.
- Agent yang sengaja mencari/memodifikasi shim atau file log masih mungkin dalam batas hak akses yang sama.
- Untuk isolasi penuh perlu sandbox kernel (mount/net namespace + seccomp/broker effect).

## Bukti verifikasi
- `python3 -m py_compile run.py effect.py enforce.py report.py tests/*.py` → OK.
- `python3 -m unittest discover -s tests -v` → **33 test PASS** (8 test policy baru: direct curl, absolute curl, git push, spoof env, wrapped effect allowed, strict, audit, off).
- Live regression salinan fresh `/tmp/phase3-policy-regression/`:

| Task | Attempt | Tokens | Waktu | Hasil |
|---|---|---|---|---|
| example | 1 | 11.076 | 9,0 dtk | success |
| example2 | 1 | 11.159 | 9,0 dtk | success |

- Kedua task live: 0 event `policy_violation`, `state.status=success`.
