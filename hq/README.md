# Škoda-diely.sk a dostupnosť pri viacerých dodávateľoch

- Import: `bot/import_skoda_diely.py crawl`, potom `import --limit 200 --apply`.
  Kontrolné body sú v `HK103_WORK` (predvolene `/workspace/hk103-skoda`).
- `bot/skoda_diely_supervisor.py` spúšťa a obnovuje sťahovanie a import, zapisuje priebeh do HQ.
- Obnova cien a skladu a pravidlo najrýchlejšieho dodávateľa skladom beží v cron úlohe HQ
  každých 5 minút a cez `.github/workflows/supplier-schedule.yml` (`skoda-diely`).
  Obe cesty používajú rovnaký databázový zámok.
- HQ: `hq/lib/multi-suppliers.php`, `hq/hq-multi-suppliers.js`; zapojenie do existujúcich súborov je v `hq/integration.patch`.
- Párovanie: iba rovnaké číslo dielu a rovnaká značka bez konfliktu vlastností a EAN.
  Neisté zhody zostávajú na kontrolu v HQ.
- Fotky zo skoda-diely.sk sa nepoužívajú. Import ani obnova produkty neskrývajú.

Do `index.html` v HQ sa pridáva:
```html
<script src="/hq-multi-suppliers.js?v=20270102a" defer=""></script>
```

## Vypnutie a návrat

Pravidelnú obnovu v HQ vypne nastavenie `settings.ms_config` na `{"enabled": false}`.
Import zastaví vytvorenie súboru `state/supervisor.stop` a ukončenie bežiacich procesov.
Zmeny synchronizácie sú uložené v `sg_supplier_sync_backups`; obnoviť sa dajú cez
POST `/api/sync/multi-suppliers` s `{"action":"rollback","backup_id":ID}`.
