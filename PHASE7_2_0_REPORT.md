# PHASE 7.2.0 — A/B terkontrol: atribusi kontribusi 7.2 dari 7.1

Tanggal: 29 Des 2026. Gerbang: kedua varian selesai 15 sampel; angka dari berkas JSON bench.

## 1. Desain uji

- Varian A (7.1 saja): salinan terpisah di `/tmp/opencode/harness-A/run.py`; `build_prompt` diubah — STATE dipindah SEBELUM RULES, blok `PREVIOUS ATTEMPT` (`prev_attempt_note`) dihapus. Semua komponen 7.1 (preflight, streaming, turn-budget) utuh. Produksi `/root/harness` **tidak diubah**.
- Varian B (7.1+7.2 produksi): `/root/harness/run.py` saat ini (RULES sebelum STATE + blok `PREVIOUS ATTEMPT`).
- Model: `HARNESS_MODEL=9routerx/gemini-kerja` (tidak menyesatkan default global opencode.json).
- 5 tugas di `eval_tasks/` × 3 run = 15 sampel per varian. Urutan run diselang-seling A/B (ganjil A→B, genap B→A) per run agar kondisi provider tidak menilangi satu sisi.
- Setiap invasi: `bench.py <tugas> --runs 1 --json`. Angka diambil dari kunci `harness` per berkas JSON. Baseline opencode langsung diabaikan untuk atribusi (model default tanpa HARNESS_MODEL, tidak terukur).
- Kode produksi tidak disentuh; hanya pengukuran.

## 2. Hasil per varian

| Metrik | Varian A (7.1 saja) | Varian B (7.1+7.2) |
|---|---:|---:|
| sampel | 15 | 15 |
| pass@1 | 1.0 | 1.0 |
| passed_runs | 15 | 15 |
| token/sukses | 15455.27 | 16090.2 |
| median token | 13924.0 | 17882.0 |
| mean token | 15455.27 | 16090.2 |
| total token | 231829 | 241353 |
| median elapsed (s) | 16.49 | 13.76 |
| cache-read ratio | 0.0184 | 0.0433 |
| failure taxonomy | semua 0 | semua 0 |

Sumber: `/tmp/opencode/ab720/runs/A_*_run*.json` dan `B_*_run*.json`; ringkasan di `/tmp/opencode/ab720/summary.json`.

## 3. Atribusi 7.2 (B − A), ditulis apa adanya

- pass@1: A=1.0 → B=1.0, **delta 0.0 poin**. 7.1 sudah bawa pass@1 ke 1.0 (ceiling pada tugas ini), 7.2 tidak dapat menaikkan lagi.
- token/sukses: A=15455.27 → B=16090.2, **delta +634.93 (+4.11%)**. 7.2 **memburuk** token/sukses sebesar 4.11%, bukan hemat.
- median token: A=13924.0 → B=17882.0 (+3958).
- cache-read ratio: A=0.0184 → B=0.0433 (kedua kecil; B sedikit lebih tinggi).
- median elapsed: A=16.49s → B=13.76s (−2.73s).
- failure taxonomy: keduanya nol (tidak ada beda).

Kesimpulan atribusi: kontribusi 7.2 pada fase ini **nol pada pass@1 dan negatif pada token** (memburuk ~4.11% token/sukses, median token +3958) pada model `gemini-kerja` dengan lima tugas eval ini. Tidak ada bukti bahwa 7.2 hemat token di konfigurasi ini.

Catatan kejujuran: semua tugas sukses attempt 1, sehingga blok `PREVIOUS ATTEMPT` (hanya muncul attempt ≥ 1) tidak pernah aktif; perbedaan token datang dari urutan RULES/STATE saja dan variansi provider (gemini-kerja variansi tinggi per `PLAN.md` §6). Hasil ini tidak membatalkan gate 7.2 sebelumnya (harness vs baseline opencode langsung), tapi menunjukkan manfaat 7.2 **tidak dapat diatribusikan secara isolasi sebagai hemat token** — bagian besar kemenangan sebelumnya atas baseline opencode langsung datang dari 7.1 (streaming/preflight/budget) dan dari selisih harness vs opencode mentah, bukan dari 7.2.

## 4. Verifikasi aturan fase

- `python3 -m unittest discover -s tests -q` → 58 tes OK.
- `python3 -m py_compile run.py evolve.py` → OK (produksi tidak diubah).
- Default global opencode.json tidak diubah. Model lewat HARNESS_MODEL.
- Tidak ada publish; folder di luar /root/harness tidak disentuh (salinan uji di /tmp/opencode, izin baca).

## 5. Keputusan gate 7.2.0

**LULUS** (kedua varian 15 sampel, angka dari JSON bench), dengan kesimpulan atribusi di atas. Fase berikutnya (7.2.1, 7.2.2, 7.2.3) tetap berjalan menurut urutan; 7.2.2 tuas cache-read (0.35 → 0.8) dan 7.2.3 token/sukses (< 15390) harus menargetkan komponen lain, bukan asumsi bahwa 7.2 sudah hemat.
