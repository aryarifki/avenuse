# Phase 3 terakhir — Benchmark harness vs baseline

Tanggal: 2026-12-29. File baru: `bench.py`, task uji di `/tmp/benchmark/tasks/`.

## Metrik
- pass/success rate: task mencapai status `success` (harness) atau checks.sh exit 0 (baseline).
- total tokens: input+output+reasoning+cache_read+cache_write.
- elapsed: waktu wall-clock per task (detik).
- cache hit: cache_read (token served dari prefix cache opencode).

## Setup
- Harness: salinan fresh tiap task, `python3 run.py <task>`, lalu `report.py --json`.
- Baseline: salinan fresh tiap task, `opencode run --standalone --format json` langsung dengan prompt objektif, lalu `checks.sh` dijalankan manual untuk putus pass/fail. Tidak ada verifikasi harness (checks.sh, token accounting, recovery, policy).
- Task uji (3): `simple` (buat out.txt="done"), `calc` (buat create.py print 55), `twofile` (buat a.txt="alpha", b.txt="beta").

## Hasil (dua run, menunjukkan variansi model/provider)
Run 1:

| task | mode | pass | tokens | cache_r | cache_w | elapsed |
|---|---|---|---|---|---|---|
| calc | harness | True | 21467 | 4336 | 0 | 29.45s |
| calc | baseline | True | 15576 | 0 | 0 | 39.64s |
| simple | harness | True | 12096 | 0 | 0 | 8.59s |
| simple | baseline | True | 10105 | 0 | 0 | 13.53s |
| twofile | harness | True | 12354 | 0 | 0 | 9.63s |
| twofile | baseline | True | 11563 | 0 | 0 | 17.76s |

Run 2:

| task | mode | pass | tokens | cache_r | cache_w | elapsed |
|---|---|---|---|---|---|---|
| calc | harness | True | 16921 | 0 | 0 | 13.29s |
| calc | baseline | True | 12306 | 0 | 0 | 16.98s |
| simple | harness | True | 7963 | 0 | 0 | 6.98s |
| simple | baseline | True | 12631 | 0 | 0 | 33.80s |
| twofile | harness | True | 12658 | 0 | 0 | 14.53s |
| twofile | baseline | True | 9887 | 0 | 0 | 11.63s |

## Ringkasan
- Success rate: harness 100% (3/3), baseline 100% (3/3) — sama.
- Token: overlap besar antar run; harness terkadang lebih tinggi (overhead prompt CONTRACT/STATE/RULES) terkadang lebih rendah. Tidak ada perbedaan konsisten yang berarti.
- Waktu: harness cenderung lebih cepat (run1 15.89s vs 23.64s; run2 11.6s vs 20.8s), tetapi variansi tinggi; tidak dapat menyatakan signifikansi tanpa lebih banyak run.
- Cache hit: hampir selalu 0; satu run calc-harness 4336 cache_read (variansi provider prefix caching). Tidak tersedia metrik cache hit yang stabil dari opencode saat ini.

## Kesimpulan jujur
- Tidak ada regresi fungsional: semua task lolos baik di harness maupun baseline.
- Overhead harness (prompt lebih panjang, verifikasi checks.sh) tidak menyebabkan penurunan success rate atau penambahan token/waktu yang konsisten dan besar dalam ukuran sampel ini.
- Variansi model/provider sangat tinggi (token dan waktu bervarib lipat antar run); butuh lebih banyak run (mis. 10+) dan uji statistik untuk mengklaim perbedaan yang signifikan.

## Cara menjalankan ulang
```bash
python3 /root/harness/bench.py /tmp/benchmark/tasks
python3 /root/harness/bench.py /tmp/benchmark/tasks --json
```
