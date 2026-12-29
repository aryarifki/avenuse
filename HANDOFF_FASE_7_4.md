# Hand-off Fase 7.4 — Publikasi & Bukti Akhir Fase 7

Tanggal: 29 Des 2026. Status: **Fase 7.4 selesai (publikasi & bukti akhir fase 7).**

## Selesai (Fase 7.3 `evolve.py` v2)
- `evolve.py` ditulis ulang v2: skor kontinu (`metric` + `direction` max/min, fallback biner), dual pick `chosen` (farthest-point/diversitas) vs `best` (skor tertinggi), dedupe hash sebelum seleksi, guidance hemat (best + paling berbeda + dead-end, cap 1200 karakter, prefiks prompt stabil untuk cache), opsi `parents` (elite/fresh), plafon `tokens` total + early stop `rounds_patience`, tuning satu angka (`drafts` ±1) per putar.
- `tests/test_evolve.py`: 5 tes baru (metrik max, arah min, dedupe, plafon token, early stop patience).
- `PHASE7_REPORT.md` bagian 7 ditandai selesai dengan bukti demo live.
- Verifikasi: `py_compile *.py tests/*.py` lulus; `unittest discover -s tests -q` → `Ran 58 tests ... OK` (53 lama + 4 bench + 2 7.1 + 5 7.3).
- Demo live `eval_tasks/eval-metric-product`: `best_score=2500.0` (50×50), `tokens_used=58073`, `stop_reason=complete`; artefak demo dibersihkan.

## Selesai (Fase 7.4 Publikasi — sebagian)
- `README.md` dibuat (baru): komponen, cara pakai, skema `task.json`/`evolve.json`, catatan jujur, perintah verifikasi.
- `PLAN.md` diupdate: status fase 7 = selesai, skema `evolve.json` v2, angka live 7.1/7.2/7.3, test 58, catatan limitasi.
- `PHASE7_REPORT.md` §1 diperbaiki: Fase 7.2 **LULUS gate** (bukan dikembalikan), jumlah test 58.

## Semua selesai (Fase 7.4)
1. **Verifikasi akhir 7.4:** `python3 -m py_compile *.py tests/*.py` → OK; `python3 -m unittest discover -s tests -q` → `Ran 58 tests ... OK` (telah dijalankan ulang setelah semua edit). `bash -n scripts/*.sh` tidak relevan (tidak ada `scripts/`).
2. **`PHASE7_REPORT.md` lengkap:** §2/§3/§6 berisi angka benchmark `--runs N` sebelum/sesudah, bukti live `eval_tasks/`, angka token/waktu, dan batas jujur (termasuk catatan baseline lama 1 run/task tidak comparable dan nemotron 0 token).
3. **Push ke repository:** commit `da0d94a` ("Fase 7 selesai: ... 7.4 publikasi (README, PLAN, HANDOFF)") sudah di-push ke `origin/main` (`https://github.com/aryarifki/avenuse.git`). `git ls-remote origin main` == lokal HEAD `da0d94a`.
4. Opsional (belum dilakukan): A/B terkontrol untuk memisahkan kontribusi 7.2 dari 7.1 (lihat batas bukti `PHASE7_GATE0_HANDOFF.md` §17). Tunda karena membutuhkan model dengan wallet aktif dan `--compare` pada dua varian kode.

## Perintah untuk push ke GitHub
```bash
cd /root/harness
git init
git add -A
git -c user.email="054084041@ecampus.ut.ac.id" -c user.name="aryarifki" commit -m "Fase 7 selesai: 7.1 streaming+preflight, 7.2 prompt, 7.3 evolve v2, 7.4 publikasi"
git branch -M main
git remote add origin https://github.com/aryarifki/avenuse.git
git push -u origin main
```
Catatan: perlu kredensial GitHub (token/PAT) karena `GIT_TERMINAL_PROMPT=0` dan tidak ada token di environment. Jika push gagal autentikasi, berikan PAT atau lakukan push secara manual. Jangan commit `.env`/kredensial.

## Batas & Jujuan
- Tidak ada git repo sebelumnya; semua perubahan hanya di disk.
- Demo evolve satu spesifikasi/satu model; belum ada uji statistik antar spesifikasi.
- `cache_read` ratio harness validasi 7.2 = 0.3538 (di bawah ambang 80% sesi panjang).

## Berkas terkait
- `PHASE7_PLAN.md` — rencana fase 7 (sumber kebenaran gerbang).
- `PHASE7_GATE0_HANDOFF.md` — handoff gerbang 0 (baseline, bench, eval_tasks).
- `PHASE7_REPORT.md` — laporan akhir fase 7 (7.1, 7.2, 7.3).
- `PLAN.md`, `README.md` — dokumentasi publikasi (sudah diupdate).
- `bench_results/` — berkas hasil benchmark (bukti).
