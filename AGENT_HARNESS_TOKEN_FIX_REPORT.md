# Laporan Perbaikan Agen `@harness` — Batasi Bacaan Pembungkus

Tanggal: 30 Des 2026. Status: **selesai, gerbang token LULUS**.

## Masalah

Uji e2e sebelumnya: token total 65.985 untuk tujuh kali token pekerja harness (8.519). Penyebab terukur: agen pembungkus membaca `run.py` penuh (72 KB) dan mengulang verifikasi. Prompt segar sudah ramping (3.843), jadi pemborosan ada di perilaku, bukan prompt.

## Perubahan di `agents/harness.md`

1. **Larangan baca kode harness (eksplisit di system prompt).** Dilarang membaca `run.py`, `bench.py`, `evolve.py`, `learn.py`, `effect.py`, `enforce.py`, `manage.py`, `report.py`, atau berkas kode harness lain. Larangan juga meliputi glob/grep ke berkas itu. Kontrak (bentuk `task.json`, `checks.sh`, cara panggil `run.py`) ditulis langsung di prompt, jadi pembungkus tidak perlu membuka sumber.
2. **Batasan bacaan.** Hanya boleh membaca: `PLAN.md` bila perlu, satu contoh task yang ada (`tasks/example/task.json` + `checks.sh`), dan berkas proyek yang disebut pemilik. Di luar itu tidak membaca. Tanpa globbing eksploratif, tanpa membaca log/state/event kecuali gerbang gagal dan pemilik minta.
3. **Laporan token terpisah.** Format laporan vonis wajib memisahkan `worker tokens` (nilai `tokens` dari `run.py`, pekerja `min`) dan `wrapper tokens` (sesi pembungkus), plus `total tokens`. Dilarang menggabung jadi satu angka.

## Hasil uji e2e ulang (tugas kecil sama, via `@harness`)

Sesi: `opencode run --format json --standalone --agent harness` di `/root/harness`, model `9routerx/nousai/nous/deepseek-v4.1-flash-1214-free`.

| Metrik | Sebelum | Sesudah |
|---|---|---|
| Token pekerja harness (`min`) | 8.519 | 12.970 (input 12.764, output 206) |
| Token total sesi pembungkus | 65.985 | **19.217** (input 18.547, output 670, cache 0) |
| Rasio total / pekerja | ~7,7x | **1,48x** |
| Prompt segar agen | 3.843 | 4.198 |

- Vonis: `status success`, `check_exit 0`, `turns_without_token 0` (tak ada `token_unknown`), `stop_reason null`.
- Delivery: `tasks/e2e-harness/work/hasil.txt` = `halo-harness`.
- Pembungkus tidak membuka satu pun berkas kode harness; string `run.py` di stream hanya dari perintah `python3 run.py tasks/e2e-harness`, bukan baca berkas.

## Gerbang

| Gerbang | Ambang | Hasil | Status |
|---|---|---|---|
| Total uji ≤ 2x token pekerja | ≤ 25.940 | 19.217 | LULUS |
| Prompt segar < 10.000 | < 10.000 | 4.198 | LULUS |
| `python3 -m unittest discover -s tests -q` | 65 OK | `Ran 65 tests ... OK` | LULUS |

Tidak ada gerbang yang dilonggarkan.

## Artefak

- `tasks/e2e-harness/` (task.json, checks.sh, work/hasil.txt, logs, state) adalah artefak uji, bukan kode produksi. **Dihapus sesudah uji ulang** karena bukti angka sudah dicatat di laporan ini. Bila pemilik ingin memeriksa ulang, jalankan uji lagi dari nol.

## Catatan jujur

- Angka token diambil dari stream JSON `opencode run --format json` (pembungkus) dan `tasks/e2e-harness/state.json` (pekerja), bukan perkiraan prompt-size.
- Rate limit free 8 req/menit sesekali memicu retry; tidak mengubah hasil vonis.
- Config pribadi `/root/.config/opencode/opencode.json` tidak diubah. Symlink agen `harness.md` tetap menunjuk ke repo.
