# Laporan Live Test Fase 2 — recovery `outcome_unknown` + idempotency

Tanggal: 2026-12-29. Model live via `/root/.opencode/bin/opencode` (`min`), bukan fake.
Semua task sementara di `/tmp/phase2-live-0d7hl9bi/`.

## Skenario 1 — outcome_unknown + reconcile + replay key sama

Task: `task/` — agent wajib jalankan `effect.py --key live:send --reconcile 'bash reconcile.sh' -- python3 send_once.py`.
`send_once.py` menambah 1 baris ke `calls.log`, menulis `sent.marker`, lalu exit 7 (response hilang).
`checks.sh`: `out.txt=done`, `calls.log` tepat 1 baris, `sent.marker` ada, ledger `live:send=confirmed`.

Hasil: **success attempt 1**.
- Effect attempt 1: exit 7 → status `outcome_unknown`.
- Reconcile pertama exit 5 (marker terlalu muda) → agent tetap di key sama, tunggu ~8 detik, jalankan ulang command sama.
- Reconcile kedua exit 0 → status `confirmed`, `confirmed_by=reconcile`; perintah tidak dieksekusi ulang.
- `calls.log`: **1 baris** (`call 1798476438.3915734`).
- `out.txt=done`; `checks.sh` exit 0.
- Token: input 24.158, cache_read 1.792, output 536, reasoning 154 (total 26.640). 6 step tool.

## Skenario A — turn ambigu (reply/exit hilang) setelah effect sukses

Task: `taskA/` — wrapper `drop-reply-opencode` menjalankan opencode asli, lalu menghapus `out.txt`, membuang stdout, exit 3.

Hasil: **success attempt 3**; effect tetap **1 baris** di `calls.log`.
- Attempt 1: rc=3 → `outcome=outcome_unknown`; recovery jalan (pending effect kosong karena sudah confirmed), check gagal (out.txt hilang).
- Attempt 2 dan 3: opencode kena timeout 120s (`rc=124`, `minutes=2`), output JSON tidak sempat tertangkap → token tercatat 0; attempt 3 sudah sempat menulis `out.txt` sebelum timeout.
- Verifikasi independen `checks.sh` exit 0 → `success`.
- Kekurangan nyata: timeout membunuh turn tanpa reply/token/session; akuntansi token hilang (0). Sesi mulai baru karena stdout dibuang.

## Skenario B — harness mati di tengah turn (crash mid-turn)

Task: `taskB/` — process group di-SIGKILL setelah agent membuat effect (`calls.log` ada), sebelum harness menulis event/check.
Saat crash: `state.json` berisi `in_progress.attempt=1`; ledger `liveB:send=outcome_unknown`; `states` tokens 0; `events.jsonl` belum ada.

Restart `python3 run.py taskB`: **success attempt 2**.
- Event `recovery_needed` (pending effect `liveB:send`).
- Recovery reconcile ledger: exit 0 → `confirmed`, `calls.log` tetap **1 baris**.
- Recovery check exit 1 (out.txt belum ada).
- Attempt 2 (sesi baru `ses_d426758faffedh1JYwOg4rf6UQ`): agent lihat ledger, tulis `out.txt`, cek manual; timeout 120s (`rc=124`) sebelum balasan final.
- `checks.sh` exit 0 → success. Token attempt 2: input 12.500, output 283, reasoning 130 (total 12.913).

## Ringkasan bukti

| Skenario | Attempt | Effect call | Status akhir |
|---|---|---|---|
| 1 (reconcile) | 1 | 1 | success |
| A (reply hilang) | 3 | 1 | success |
| B (crash mid-turn) | 2 | 1 | success |
| A2 (timeout parsial) | 2 | 1 | success |

Tidak ada duplikasi effect di ketiga skenario live.

## Temuan / batas

1. Timeout turn (default `minutes` → subprocess timeout) memotong opencode; token/session/balasan bisa hilang dari event. Verifikasi `checks.sh` tetap jalan, tapi laporan token undercount. Perbaikan: flush/parse stdout parsial atau naikkan budget waktu saat step agent panjang.
2. Agent kadang menjalankan `checks.sh` dari path salah (`work/checks.sh`) lalu `find /`; membakar waktu sampai timeout. Prompt sudah bilang checks.sh milik harness, tapi agent tetap mencoba.
3. Idempotency hanya untuk aksi lewat `effect.py`; perintah shell/network langsung di luar wrapper belum dicegat.
4. Skenario A memakai wrapper yang membuang stdout; token 0 di skenario itu artefak uji, bukan angka model.

## Perbaikan timeout parsing + rerun Skenario A (taskA2)

Perubahan `run.py`:
- Turn dijalankan dengan `Popen(start_new_session=True)`; stdout/stderr dialirkan ke `logs/turn-NNN.stdout.jsonl` dan `turn-NNN.stderr.log`.
- Saat timeout: kill seluruh process group (`SIGKILL`), lalu parse stdout parsial yang sudah ter-flush.
- Event `turn` mencatat `timed_out`, `log`, `stderr_tail`; token/session dari step_finish parsial ikut dihitung.

Rerun live `taskA2`: wrapper menjalankan opencode asli, membuang `out.txt` setelah turn 1 selesai, lalu sleep melewati batas waktu 120 dtk (simulasi reply hilang + timeout). Effect `liveA2:send` tetap lewat `effect.py`.

Hasil: **success attempt 2**.
- Attempt 1: `rc=124`, `outcome=outcome_unknown`, `timed_out=true`, `secs=120.0`, session `ses_d42523d2affej51BCe904Wspe5`.
  Token terbaca dari stdout parsial: input 4.528, output 599, reasoning 222, cache_read 14.080 (total 19.429). `logs/turn-001.stdout.jsonl` 19 baris JSON valid, total token di log = 19.429 (sama dengan event).
- Recovery: effect sudah `confirmed` oleh reconcile agent, `calls.log` tetap 1 baris; check gagal karena `out.txt` dihapus.
- Attempt 2: sesi sama dilanjutkan, `rc=0`, 13,4 dtk, token input 2.471, output 363, reasoning 974, cache_read 13.056 (total 16.864); log cocok 16.864. `checks.sh` exit 0.
- Total token state: input 6.999, output 962, reasoning 1.196, cache_read 27.136 (total 36.293). Tidak ada duplikasi effect (`calls.log` 1 baris).

Unit test tambahan: `test_timeout_parses_partial_stdout_for_tokens` (total 9 test PASS).
