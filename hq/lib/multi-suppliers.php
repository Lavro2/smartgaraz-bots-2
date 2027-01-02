<?php
declare(strict_types=1);
/** Viac dodávateľov na produkt, pravidelná obnova cien/skladu Škoda-diely.sk a najrýchlejší dodávateľ skladom. */
function ms_get(string $k, $default = []) {
    $v = qv('SELECT svalue FROM settings WHERE skey = ?', ['ms_' . $k]);
    if ($v === null || $v === false) return $default;
    $d = is_array($v) ? $v : json_decode((string)$v, true);
    return is_array($d) ? $d : $default;
}
function ms_set(string $k, $v): void {
    exec_sql('INSERT INTO settings (skey, svalue) VALUES (?, ?) ON DUPLICATE KEY UPDATE svalue = VALUES(svalue)', ['ms_' . $k, json_encode($v, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES)]);
}
function ms_names(): array {
    static $n = null;
    if ($n === null) { $n = []; foreach (q('SELECT slug, name FROM suppliers') as $r) $n[(string)$r['slug']] = (string)$r['name']; }
    return $n;
}
function ms_name(string $s): string { $n = ms_names(); return $n[$s] ?? ($s !== '' ? $s : '—'); }
function ms_meta(array $p): array {
    if (isset($p['raw'])) { $p = is_array($p['raw']) ? $p['raw'] : (json_decode((string)$p['raw'], true) ?: []); }
    $m = [];
    foreach (($p['meta_data'] ?? []) as $x) if (is_array($x) && isset($x['key'])) $m[(string)$x['key']] = $x['value'] ?? '';
    return $m;
}
function ms_fold(string $s): string {
    $s = mb_strtolower($s);
    return strtr($s, ['á'=>'a','ä'=>'a','č'=>'c','ď'=>'d','é'=>'e','í'=>'i','ĺ'=>'l','ľ'=>'l','ň'=>'n','ó'=>'o','ô'=>'o','ŕ'=>'r','š'=>'s','ť'=>'t','ú'=>'u','ý'=>'y','ž'=>'z','–'=>'-']);
}
function ms_days(string $text, string $avail): int {
    $t = ms_fold($text);
    if (preg_match('/(\d+)\s*(?:-\s*(\d+))?\s*h\b/', $t, $m)) { $h = (int)(!empty($m[2]) ? $m[2] : $m[1]); return max(1, (int)ceil($h / 24)); }
    if (preg_match('/(\d+)\s*(?:-|az)?\s*(\d+)?\s*(?:pracovn\w*\s+)?(?:dni|den)/', $t, $m)) return max(1, (int)(!empty($m[2]) ? $m[2] : $m[1]));
    if (preg_match('/(jedneho|dvoch|troch|styroch|piatich)\s+(?:pracovn\w*\s+)?dn/', $t, $m)) return ['jedneho'=>1,'dvoch'=>2,'troch'=>3,'styroch'=>4,'piatich'=>5][$m[1]];
    return $avail === 'sr' ? 3 : ($avail === 'eu' ? 10 : 7);
}
function ms_best(array $sources, string $current): ?array {
    $ok = array_values(array_filter($sources, fn($s) => !empty($s['in_stock']) && !empty($s['delivery_days']) && in_array($s['match_type'] ?? 'primary', ['primary','perfect'], true)));
    usort($ok, function ($a, $b) use ($current) {
        $ka = [(int)$a['delivery_days'], $a['supplier'] === $current ? 0 : 1, !empty($a['nc']) ? (float)$a['nc'] : 1e9];
        $kb = [(int)$b['delivery_days'], $b['supplier'] === $current ? 0 : 1, !empty($b['nc']) ? (float)$b['nc'] : 1e9];
        return $ka <=> $kb;
    });
    return $ok[0] ?? null;
}
function ms_retail(float $nc): float {
    $base = $nc + 0.60;
    $raw = $base * 1.35;
    if ($raw - $nc < 1.50) $raw = $nc + 1.50;
    $round = function (float $v): float { $c = floor($v) + 0.90; if ($c < $v) $c += 1; return round($c, 2); };
    $retail = $round($raw);
    $floor = $round($nc * 1.20);
    return $retail < $floor ? $floor : $retail;
}
function ms_txt(string $s): string {
    return trim((string)preg_replace('/\s+/u', ' ', str_replace("\xc2\xa0", ' ', html_entity_decode(strip_tags($s), ENT_QUOTES | ENT_HTML5, 'UTF-8'))));
}
function ms_slice(string $h, string $start, string $end): string {
    $i=stripos($h,$start); if($i===false)return '';
    $i+=strlen($start); $j=stripos($h,$end,$i); if($j===false)return '';
    return substr($h,$i,$j-$i);
}
function ms_strip_blocks(string $h): string {
    foreach(['svg','script','style'] as $tag){
        $out=''; $pos=0;
        while(($i=stripos($h,'<'.$tag,$pos))!==false){
            $next=$h[$i+strlen($tag)+1] ?? '';
            if($next!=='' && !in_array($next,[' ','>',"\n","\r","\t"],true)){
                $out.=substr($h,$pos,$i-$pos+strlen($tag)+1); $pos=$i+strlen($tag)+1; continue;
            }
            $j=stripos($h,'</'.$tag,$i);
            if($j===false)break;
            $k=strpos($h,'>',$j); if($k===false)break;
            $out.=substr($h,$pos,$i-$pos); $pos=$k+1;
        }
        $h=$out.substr($h,$pos);
    }
    return $h;
}
function ms_parse_skoda(string $html): ?array {
    if (strpos($html, 'itemtype="https://schema.org/Product"') === false) return null;
    $h = ms_strip_blocks($html);
    $av = ms_slice($h,'<div class="availability">','</div');
    if ($av === '') return null;
    $am=[1=>$av];
    $ah = $am[1]; $at = ms_txt($ah);
    $pi=strpos($h,'itemprop="price"');
    $pricePart=$pi===false?'':substr($h,$pi,200);
    if (!preg_match('/itemprop="price"\s+content="([\d.]+)"/', $pricePart, $pm) || (float)$pm[1] <= 0) return null;
    $schema = strpos($ah, 'schema.org/InStock') !== false;
    $oos = (bool)preg_match('/nie je skladom|nedostupn|vypredan|na objednávku|schema\.org\/OutOfStock|Discontinued/iu', $ah) && !$schema;
    $in = $schema && !$oos;
    $qty = null;
    if (preg_match('/SKLADOM\s+(\d+)\s*ks/iu', $at, $m) || preg_match('/Posledný\s+(\d+)\s*kus/iu', $at, $m)) $qty = (int)$m[1];
    $t = mb_strtolower($at); $dd = null;
    if (preg_match('/do\s+(\d+)\s*(?:pracovn\p{L}*\s+)?(?:dní|dni|dňa)/u', $t, $m)) $dd = (int)$m[1];
    elseif (preg_match('/do\s+(\p{L}+)\s+(?:pracovn\p{L}*\s+)?(?:dní|dni)/u', $t, $m)) {
        $w = ms_fold($m[1]);
        $dd = ['jedneho'=>1,'dvoch'=>2,'troch'=>3,'styroch'=>4,'piatich'=>5,'siestich'=>6,'siedmich'=>7,'osmich'=>8,'deviatich'=>9,'desiatich'=>10][$w] ?? null;
    }
    if ($dd === null && preg_match('/do\s+(\d+)\s*(?:týždňov|týždne|týždeň)/u', $t, $m)) $dd = (int)$m[1] * 7;
    if ($in && !$dd) $dd = 3;
    $oe = '';
    $oi=strpos($h,'id="product-id">');
    $oePart=$oi===false?'':substr($h,$oi,2000);
    if (preg_match('#id="product-id">\s*<li>(.*?)</li>#s', $oePart, $m)) $oe = (string)preg_replace('/[^A-Z0-9]/', '', strtoupper(ms_txt($m[1])));
    return ['nc'=>(float)$pm[1], 'in_stock'=>$in ? 1 : 0, 'stock_qty'=>$in ? $qty : 0,
        'delivery_days'=>$in ? $dd : null, 'delivery_text'=>$in ? "do {$dd} pracovných dní" : 'nie je skladom',
        'avail'=>$in ? ($dd <= 3 ? 'sr' : 'eu') : 'na', 'oe'=>$oe];
}
function ms_backup(int $pid, string $kind, array $before): int {
    exec_sql('INSERT INTO sg_supplier_sync_backups (product_id, kind, before_json, created_at) VALUES (?, ?, ?, UTC_TIMESTAMP())',
        [$pid, $kind, json_encode($before, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR)]);
    return (int)db()->lastInsertId();
}
function ms_snapshot(array $p): array {
    $keys = ['_cost_price','_delivery_days','_delivery_text','_sg_avail','_sg_avail_src','_sg_avail_oos','_sg_buy_supplier','_sg_buy_supplier_nc','_sg_buy_supplier_url'];
    $m = ms_meta($p); $meta = [];
    foreach ($keys as $k) if (array_key_exists($k, $m)) $meta[$k] = $m[$k];
    return ['id'=>(int)$p['id'], 'status'=>$p['status'] ?? '', 'stock_status'=>$p['stock_status'] ?? '',
        'manage_stock'=>$p['manage_stock'] ?? false, 'stock_quantity'=>$p['stock_quantity'] ?? null,
        'regular_price'=>$p['regular_price'] ?? '', 'meta'=>$meta,
        'images'=>array_map(fn($i) => (int)$i['id'], $p['images'] ?? [])];
}
function ms_restore_payload(array $before): array {
    $meta = [];
    foreach (['_cost_price','_delivery_days','_delivery_text','_sg_avail','_sg_avail_src','_sg_avail_oos','_sg_buy_supplier','_sg_buy_supplier_nc','_sg_buy_supplier_url'] as $k)
        $meta[] = ['key'=>$k, 'value'=>$before['meta'][$k] ?? ''];
    $p = ['regular_price'=>(string)$before['regular_price'], 'manage_stock'=>$before['manage_stock'], 'meta_data'=>$meta];
    if ($before['manage_stock'] === true && $before['stock_quantity'] !== null) $p['stock_quantity'] = $before['stock_quantity'];
    else $p['stock_status'] = $before['stock_status'];
    return $p;
}
/** Write only stock/price fields, verify the result and restore immediately on mismatch. Never changes publication or images. */
function ms_write(array $live, array $payload, string $kind): void {
    $pid = (int)$live['id'];
    unset($payload['status'], $payload['images']);
    $before = ms_snapshot($live);
    $bid = ms_backup($pid, $kind, ['product'=>$before, 'sources'=>q('SELECT * FROM sg_supplier_sources WHERE product_id = ?', [$pid])]);
    $meta = [];
    if (isset($payload['meta'])) { foreach ($payload['meta'] as $k=>$v) $meta[] = ['key'=>$k,'value'=>$v]; $payload['meta_data'] = $meta; unset($payload['meta']); }
    try {
        $after = wc('products/' . $pid, 'PUT', [], $payload)['data'];
        $a = ms_snapshot($after);
        $ok = $a['status'] === $before['status'] && $a['images'] === $before['images'];
        foreach (['stock_status','regular_price'] as $k) if (array_key_exists($k, $payload) && (string)$a[$k] !== (string)$payload[$k]) {
            if ($k === 'regular_price' && is_numeric($a[$k]) && is_numeric($payload[$k]) && abs((float)$a[$k] - (float)$payload[$k]) < 0.001) continue;
            $ok = false;
        }
        foreach ($meta as $x) if ((string)($a['meta'][$x['key']] ?? '') !== (string)$x['value']) $ok = false;
        if (!$ok) throw new RuntimeException("Overenie zápisu produktu {$pid} zlyhalo.");
        if (function_exists('upsert_product')) upsert_product($after);
    } catch (Throwable $e) {
        try {
            $r = wc('products/' . $pid, 'PUT', [], ms_restore_payload($before))['data'];
            exec_sql('UPDATE sg_supplier_sync_backups SET rolled_back = 1 WHERE id = ?', [$bid]);
            if (function_exists('upsert_product')) upsert_product($r);
        } catch (Throwable $e2) { error_log('multi-suppliers rollback ' . $pid . ': ' . $e2->getMessage()); }
        throw $e;
    }
}
function ms_save_source(int $id, array $d): void {
    exec_sql('UPDATE sg_supplier_sources SET nc=?, stock_qty=?, in_stock=?, delivery_days=?, delivery_text=?, avail=?, checked_at=UTC_TIMESTAMP() WHERE id=?',
        [$d['nc'], $d['stock_qty'], $d['in_stock'] ? 1 : 0, $d['delivery_days'], mb_substr((string)$d['delivery_text'],0,200), (string)$d['avail'], $id]);
}

/** Refresh non-Škoda sources from independent supplier data. Never copy aggregated fastest-supplier availability back into a supplier. */
function ms_refresh_other_sources(int $cursor, int $limit, bool $dry): array {
    $rows = q("SELECT s.*, p.supplier AS p_supplier, p.stock_status AS p_stock, p.raw AS p_raw, p.supplier_stock AS p_qty,
                      p.supplier_stock_text AS p_qty_text, p.supplier_stock_at AS p_qty_at
               FROM sg_supplier_sources s
               JOIN wc_products p ON p.id = COALESCE(s.matched_product_id, s.product_id)
               WHERE s.supplier <> 'koda-diely-sk' AND s.id > " . max(0,$cursor) . " ORDER BY s.id LIMIT " . max(1,$limit));
    $changed = 0;
    foreach ($rows as $s) {
        $cursor = (int)$s['id'];
        if ((string)$s['p_supplier'] !== (string)$s['supplier']) continue;
        $raw = is_array($s['p_raw']) ? $s['p_raw'] : (json_decode((string)$s['p_raw'], true) ?: []);
        $m = ms_meta($raw);
        $src = (string)($m['_sg_avail_src'] ?? '');
        $derived = str_starts_with($src, 'Najrýchlejší skladom:') || $src === 'Žiadny dodávateľ nemá skladom';
        $gone = trim((string)($m['_sg_supplier_gone'] ?? '')) !== '';
        $d = ['nc'=>$s['nc'], 'stock_qty'=>$s['stock_qty'], 'in_stock'=>(int)$s['in_stock'], 'delivery_days'=>$s['delivery_days'],
              'delivery_text'=>(string)$s['delivery_text'], 'avail'=>(string)$s['avail']];
        $known = false;
        if ($gone) { $known = true; $d['in_stock'] = 0; }
        elseif (!$derived) {
            $known = true;
            $av = (string)($m['_sg_avail'] ?? '');
            $d['in_stock'] = in_array($s['p_stock'], ['instock','onbackorder'], true) && $av !== 'na' ? 1 : 0;
            if ($d['in_stock']) {
                if ($av !== (string)$s['avail'] || empty($s['in_stock'])) {
                    $d['delivery_days'] = ms_days((string)($m['_delivery_text'] ?? ''), $av);
                    $d['delivery_text'] = (string)($m['_delivery_text'] ?? '');
                    $d['avail'] = $av;
                }
            }
        }
        if (!$gone && $s['p_qty_at'] && $s['p_qty'] !== null) {
            $age = time() - strtotime((string)$s['p_qty_at']);
            // Independent HQ supplier check. Only use recent checks.
            if ($age >= 0 && $age <= 3 * 86400 && ($derived || !$known)) {
                $known = true;
                $d['in_stock'] = (int)$s['p_qty'] > 0 ? 1 : 0;
                $d['stock_qty'] = (int)$s['p_qty'];
            }
        }
        if (!$known) continue;
        if (!$d['in_stock']) { $d['delivery_days'] = null; $d['avail'] = 'na'; }
        elseif (!$d['delivery_days']) {
            $d['delivery_days'] = $s['supplier'] === 'qparts' ? 12 : 7;
            $d['avail'] = 'eu';
        }
        if (isset($m['_cost_price']) && is_numeric($m['_cost_price']) && (float)$m['_cost_price'] > 0) $d['nc'] = (float)$m['_cost_price'];
        $diff = (int)$d['in_stock'] !== (int)$s['in_stock']
            || (int)$d['delivery_days'] !== (int)$s['delivery_days']
            || (string)$d['avail'] !== (string)$s['avail']
            || abs((float)$d['nc'] - (float)$s['nc']) >= 0.001;
        if ($diff) {
            $changed++;
            if (!$dry) {
                ms_backup((int)$s['product_id'], 'source', ['sources'=>q('SELECT * FROM sg_supplier_sources WHERE id = ?', [(int)$s['id']])]);
                ms_save_source((int)$s['id'], $d);
            }
        }
    }
    return ['cursor'=>count($rows) < $limit ? 0 : $cursor, 'checked'=>count($rows), 'changed'=>$changed];
}

function ms_apply_product(int $pid, bool $dry): array {
    $srcs = q('SELECT * FROM sg_supplier_sources WHERE product_id = ?', [$pid]);
    $distinct = array_unique(array_column($srcs, 'supplier'));
    if (count($distinct) < 2) return ['changed'=>0];
    $p = q1('SELECT id, supplier, status, stock_status, raw FROM wc_products WHERE id = ?', [$pid]);
    if (!$p || in_array($p['status'], ['trash','auto-draft'], true)) return ['changed'=>0];
    $best = ms_best($srcs, (string)$p['supplier']);
    $decide = function (array $live, array $m) use ($best, $p): ?array {
        $cur = (string)($m['_sg_avail'] ?? '');
        $stock = (string)$live['stock_status'];
        if ($best === null) {
            if ($stock === 'outofstock') return null;
            return ['stock_status'=>'outofstock', 'meta'=>['_sg_avail'=>'na','_sg_avail_oos'=>'1','_sg_avail_src'=>'Žiadny dodávateľ nemá skladom',
                '_sg_buy_supplier'=>' ','_sg_buy_supplier_nc'=>' ','_sg_buy_supplier_url'=>' ']];
        }
        $days = (int)$best['delivery_days'];
        $av = in_array($best['avail'], ['sr','eu'], true) ? $best['avail'] : ($days <= 3 ? 'sr' : 'eu');
        $buy = (string)($m['_sg_buy_supplier'] ?? '');
        if (trim($buy) === '') $buy = (string)$p['supplier'];
        if (!in_array($cur, ['sr','eu','na'], true) && $best['supplier'] === $p['supplier'] && $stock !== 'outofstock') return null;
        $need = $stock === 'outofstock' || $cur !== $av || $buy !== $best['supplier'];
        if (!$need && $best['supplier'] === 'koda-diely-sk' && $best['nc'] !== null && isset($m['_sg_buy_supplier_nc']) && is_numeric($m['_sg_buy_supplier_nc'])
            && abs((float)$m['_sg_buy_supplier_nc'] - (float)$best['nc']) >= 0.001) $need = true;
        if (!$need) return null;
        $payload = ['stock_status'=>'instock','meta'=>[
            '_sg_avail'=>$av, '_sg_avail_oos'=>'',
            '_sg_avail_src'=>'Najrýchlejší skladom: '.($best['supplier']==='koda-diely-sk'?'Škoda-diely.sk':$best['supplier'])." ({$days} dní)",
            '_delivery_days'=>(string)$days,
            '_sg_buy_supplier'=>(string)$best['supplier'],
            '_sg_buy_supplier_nc'=>$best['nc'] === null ? '' : number_format((float)$best['nc'],2,'.',''),
            '_sg_buy_supplier_url'=>(string)$best['url']]];
        $payload['manage_stock'] = false;
        if ($payload['meta']['_sg_avail_oos'] === '') $payload['meta']['_sg_avail_oos'] = '';
        return $payload;
    };
    $plan = $decide($p, ms_meta($p));
    // Mirror can lag behind Woo; verify affected changes against live Woo.
    if ($dry) return ['changed'=>$plan ? 1 : 0, 'product_id'=>$pid, 'supplier'=>$best['supplier'] ?? null];
    if ($plan === null) {
        if ($best) {
            $flags = array_values(array_filter($srcs, fn($s)=>(int)$s['is_buy_source'] === 1));
            $m = ms_meta($p);
            if ((string)($m['_sg_buy_supplier'] ?? '') === (string)$best['supplier'] && (count($flags) !== 1 || $flags[0]['id'] != $best['id']))
                exec_sql('UPDATE sg_supplier_sources SET is_buy_source = (id = ?) WHERE product_id = ?', [(int)$best['id'],$pid]);
        }
        return ['changed'=>0];
    }
    $live = wc('products/' . $pid, 'GET', ['context'=>'edit'])['data'];
    if (in_array($live['status'] ?? '', ['trash','auto-draft'], true)) return ['changed'=>0];
    $plan = $decide($live, ms_meta($live));
    if (!$plan) { upsert_product($live); return ['changed'=>0]; }
    foreach ($plan['meta'] as $k=>$v) if ($v === ' ') $plan['meta'][$k] = '';
    ms_write($live, $plan, 'fastest');
    exec_sql('UPDATE sg_supplier_sources SET is_buy_source = (id = ?) WHERE product_id = ?', [$best ? (int)$best['id'] : 0, $pid]);
    return ['changed'=>1,'product_id'=>$pid,'supplier'=>$best['supplier'] ?? null];
}

function ms_refresh_skoda(int $limit, float $deadline, bool $dry, ?int $only = null): array {
    $sql = "SELECT s.* FROM sg_supplier_sources s WHERE s.supplier = 'koda-diely-sk' AND s.url <> ''";
    if ($only) $sql .= ' AND s.product_id = ' . $only;
    else $sql .= " AND (s.checked_at IS NULL OR s.checked_at < UTC_TIMESTAMP() - INTERVAL 20 HOUR)";
    $sql .= " ORDER BY s.checked_at IS NOT NULL, s.checked_at ASC, s.id ASC LIMIT " . max(1,$limit);
    // Fetch recently... ordering: refreshed rows move to the end.
    $rows = q($sql);
    $out = ['checked'=>0,'refreshed'=>0,'gone'=>0,'price_changes'=>0,'errors'=>[]];
    $affected = [];
    foreach ($rows as $s) {
        if (microtime(true) >= $deadline) break;
        $pid = (int)$s['product_id']; $out['checked']++;
        try {
            $u = parse_url((string)$s['url']);
            if (($u['scheme'] ?? '') !== 'https' || !in_array($u['host'] ?? '', ['www.skoda-diely.sk','skoda-diely.sk'], true)) throw new RuntimeException('Neplatná adresa Škoda-diely.sk');
            $r = sup_http_get((string)$s['url'], ['slug'=>'koda-diely-sk']);
            if (in_array((int)$r['code'], [404,410], true)) {
                $d = ['nc'=>$s['nc'],'stock_qty'=>0,'in_stock'=>0,'delivery_days'=>null,'delivery_text'=>'nie je skladom','avail'=>'na','oe'=>''];
                $out['gone']++;
            } elseif ((int)$r['code'] === 200) {
                $d = ms_parse_skoda((string)$r['body']);
                if (!$d) throw new RuntimeException('Stránku sa nepodarilo načítať');
            } else {
                if (in_array((int)$r['code'], [403,429,503], true)) { $out['errors'][] = "Škoda-diely.sk HTTP {$r['code']}"; ms_set('paused_until', ['until'=>time()+3600]); break; }
                throw new RuntimeException('HTTP ' . $r['code']);
            }
            $oldCode = (string)preg_replace('/[^A-Z0-9]/', '', strtoupper((string)$s['supplier_code']));
            if ($d['oe'] !== '' && $oldCode !== '' && $d['oe'] !== $oldCode) throw new RuntimeException('Zmenené číslo dielu na stránke dodávateľa');
            if (!$dry) {
                $changed = (int)$d['in_stock'] !== (int)$s['in_stock'] || (int)$d['delivery_days'] !== (int)$s['delivery_days']
                    || abs((float)$d['nc']-(float)$s['nc']) >= 0.001;
                if ($changed) ms_backup($pid,'source',['sources'=>[$s]]);
                // Save source only after the corresponding Woo product update succeeds; if Woo fails, retry later.
            }
            $p = q1('SELECT id, supplier, status, stock_status, regular_price, raw FROM wc_products WHERE id = ?', [$pid]);
            if ($p && $p['supplier'] === 'koda-diely-sk' && $s['match_type'] === 'primary' && !in_array($p['status'],['trash','auto-draft'],true)) {
                $multi = (int)qv('SELECT COUNT(DISTINCT supplier) FROM sg_supplier_sources WHERE product_id = ?', [$pid]) > 1;
                $m = ms_meta($p);
                $ncChanged = $d['nc'] !== null && abs((float)($m['_cost_price'] ?? 0) - (float)$d['nc']) >= 0.001;
                $stock = $d['in_stock'] ? 'instock' : 'outofstock';
                if ($ncChanged || (!$multi && ($p['stock_status'] !== $stock || (string)($m['_sg_avail'] ?? '') !== $d['avail']))) {
                    $live = $dry ? null : wc('products/' . $pid,'GET',['context'=>'edit'])['data'];
                    $payload = ['meta'=>[]];
                    if ($ncChanged) {
                        $prev = (float)($m['_cost_price'] ?? 0);
                        if ($prev > 0 && (((float)$d['nc'])/$prev > 3 || ((float)$d['nc'])/$prev < 0.33)) throw new RuntimeException('Podozrivá zmena nákupnej ceny, produkt nezmenený');
                        $payload['meta']['_cost_price'] = number_format((float)$d['nc'],2,'.','');
                        $payload['regular_price'] = number_format(ms_retail((float)$d['nc']),2,'.','');
                        $out['price_changes']++;
                    }
                    if (!$multi) {
                        $payload['stock_status'] = $stock;
                        $payload['meta']['_sg_avail'] = $d['avail'];
                        $payload['meta']['_sg_avail_oos'] = $d['in_stock'] ? '' : '1';
                        $payload['meta']['_delivery_days'] = $d['in_stock'] ? (string)$d['delivery_days'] : '';
                        $payload['meta']['_delivery_text'] = $d['delivery_text'];
                    }
                    if (!$dry && $live) {
                        if ($multi === false && !$d['in_stock'] && !empty($live['manage_stock'])) $payload['manage_stock'] = false;
                        ms_write($live,$payload,'skoda-price');
                    }
                }
            }
            if (!$dry) ms_save_source((int)$s['id'],$d);
            $out['refreshed']++;
            $affected[$pid] = true;
        } catch (Throwable $e) {
            $out['errors'][] = "Produkt {$pid}: " . mb_substr($e->getMessage(),0,150);
            // Move failed item forward slightly so one bad page does not block all others, but keep old availability.
            if (!$dry) exec_sql('UPDATE sg_supplier_sources SET checked_at = UTC_TIMESTAMP() - INTERVAL 18 HOUR WHERE id = ?', [(int)$s['id']]);
        }
        sleep(2);
    }
    $out['affected'] = array_keys($affected);
    return $out;
}

function ms_run(string $trigger, ?int $limit = null, bool $dry = false, ?int $only = null, int $budget = 45): array {
    $locked = (int)qv("SELECT GET_LOCK('sg_multi_suppliers_sync', 0)");
    if (!$locked) return ['busy'=>true];
    $t0 = microtime(true);
    try {
        $st = ms_get('state');
        $out = ['trigger'=>$trigger,'started'=>gmdate('c'),'dry'=>$dry,'errors'=>[]];
        if ($only) {
            // Test or targeted run: refresh this product regardless of age.
            $r = ms_refresh_skoda_forced($only,$dry);
        } else {
            $pause = ms_get('paused_until');
            $r = (!empty($pause['until']) && (int)$pause['until'] > time())
                ? ['checked'=>0,'refreshed'=>0,'gone'=>0,'price_changes'=>0,'errors'=>[],'affected'=>[],'paused'=>true]
                : ms_refresh_skoda($limit ?? 25, $t0 + max(5,$budget*0.72), $dry);
        }
        $out['skoda'] = array_diff_key($r,['affected'=>1,'errors'=>1]);
        $out['errors'] = array_merge($out['errors'],$r['errors']);
        $other = $only ? ['cursor'=>$st['other_cursor'] ?? 0,'checked'=>0,'changed'=>0]
            : ms_refresh_other_sources((int)($st['other_cursor'] ?? 0),300,$dry);
        $out['other'] = $other;
        $products = array_fill_keys($r['affected'],true);
        $cursor = (int)($st['product_cursor'] ?? 0);
        if ($only) $products[$only] = true;
        else {
            $list = q("SELECT product_id FROM sg_supplier_sources WHERE product_id > " . max(0,$cursor) . " GROUP BY product_id HAVING COUNT(DISTINCT supplier) >= 2 ORDER BY product_id LIMIT 100");
            foreach ($list as $x) { $products[(int)$x['product_id']] = true; }
        }
        $changed = 0; $checked = 0; $details = [];
        $affectedSet = array_fill_keys($r['affected'],true);
        $scanned = [];
        if (!$only) foreach (($list ?? []) as $x) $scanned[(int)$x['product_id']] = true;
        $complete = true;
        $ordered = array_keys($products);
        // Process affected products first, then the rotating cursor in order.
        $ordered = array_values(array_unique(array_merge($r['affected'], $only ? [$only] : array_keys($scanned))));
        foreach ($ordered as $pid) {
            if (microtime(true) > $t0 + $budget) { $complete=false; $out['interrupted']=true; break; }
            try {
                $a = ms_apply_product((int)$pid,$dry);
                $checked++; $changed += $a['changed'];
                if ($a['changed']) $details[] = $a;
            } catch (Throwable $e) { $out['errors'][] = "Produkt {$pid}: ".mb_substr($e->getMessage(),0,150); }
            if (isset($scanned[(int)$pid]) && (int)$pid > $cursor) $cursor=(int)$pid;
        }
        if ($complete && !$only && count($list ?? []) < 100) $cursor=0;
        $out['fastest']=['checked'=>$checked,'changed'=>$changed,'details'=>array_slice($details,0,20)];
        $out['finished']=gmdate('c');
        $out['seconds']=round(microtime(true)-$t0,1);
        $out['errors']=array_slice($out['errors'],0,20);
        if (!$dry) {
            $st['other_cursor']=$other['cursor']; $st['product_cursor']=$cursor;
            $st['last']=$out; $st['last_ts']=time();
            if ($trigger === 'hq-cron') $st['last_cron']=$out;
            $st['runs']=(int)($st['runs'] ?? 0)+1;
            ms_set('state',$st);
        }
        return $out;
    } finally {
        qv("SELECT RELEASE_LOCK('sg_multi_suppliers_sync')");
    }
}
/** Dedicated wrapper: targeted refresh uses the stored URL and the same parsing/write rules. */
function ms_refresh_skoda_forced(int $pid, bool $dry): array {
    $has=(int)qv("SELECT COUNT(*) FROM sg_supplier_sources WHERE product_id=? AND supplier='koda-diely-sk'",[$pid]);
    if (!$has) return ['checked'=>0,'refreshed'=>0,'gone'=>0,'price_changes'=>0,'errors'=>[],'affected'=>[]];
    return ms_refresh_skoda(20,microtime(true)+30,$dry,$pid);
}
function ms_cron(): array {
    $cfg=ms_get('config');
    if (empty($cfg['enabled'])) return ['enabled'=>false];
    $st=ms_get('state');
    if (time()-(int)($st['last_ts'] ?? 0) < 300) return ['skipped'=>'interval'];
    return ms_run('hq-cron',null,false,null,70);
}

function ms_progress(): array {
    $p=ms_get('progress');
    $created=(int)qv("SELECT COUNT(*) FROM wc_products WHERE supplier='koda-diely-sk' AND status <> 'trash'");
    $published=(int)qv("SELECT COUNT(*) FROM wc_products WHERE supplier='koda-diely-sk' AND status='publish'");
    $linked=(int)qv("SELECT COUNT(DISTINCT product_id) FROM sg_supplier_sources WHERE supplier='koda-diely-sk' AND match_type='perfect'");
    $cp=ms_get('import_counts');
    $p['created']=max($created,(int)($cp['created'] ?? 0));
    $p['published']=max($published,(int)($cp['published'] ?? 0));
    $p['linked']=$linked;
    return $p;
}
function ms_hq(array $g): void {
    $u=current_user();
    if (!$u || !is_manager($u)) { err_out('Len pre majiteľa alebo správcu.',403); return; }
    $view=(string)($g['view'] ?? 'overview');
    if ($view==='product') {
        $pid=(int)($g['id'] ?? 0);
        $rows=q('SELECT id,supplier,supplier_code,brand,url,nc,stock_qty,in_stock,delivery_days,delivery_text,avail,match_type,is_buy_source,checked_at
                 FROM sg_supplier_sources WHERE product_id=? ORDER BY supplier',[$pid]);
        $p=q1('SELECT id,name,sku,supplier,supplier_sku,supplier_url,supplier_stock,stock_status,meta_cost,raw FROM wc_products WHERE id=?',[$pid]);
        if (!$p) { err_out('Produkt neexistuje.',404); return; }
        $m=ms_meta($p);
        if (!$rows && (string)$p['supplier'] !== '') {
            $in=$p['stock_status']==='instock' || $p['stock_status']==='onbackorder';
            $rows[]=['id'=>0,'supplier'=>$p['supplier'],'supplier_code'=>$p['supplier_sku'] ?: $p['sku'],'brand'=>'','url'=>$p['supplier_url'],
                'nc'=>$p['meta_cost'],'stock_qty'=>$p['supplier_stock'],'in_stock'=>$in?1:0,
                'delivery_days'=>is_numeric($m['_delivery_days'] ?? null)?(int)$m['_delivery_days']:null,
                'delivery_text'=>(string)($m['_delivery_text'] ?? ''),'avail'=>(string)($m['_sg_avail'] ?? ''),'match_type'=>'primary','is_buy_source'=>$in?1:0,'checked_at'=>null];
        }
        $current=(string)($m['_sg_buy_supplier'] ?? '');
        if ($current==='') $current=(string)$p['supplier'];
        $src=(string)($m['_sg_avail_src'] ?? '');
        $unavailable=$p['stock_status']==='outofstock' || ($m['_sg_avail'] ?? '')==='na';
        $marked=false;
        foreach ($rows as &$r) {
            $r['supplier_name']=ms_name((string)$r['supplier']);
            $r['current']=false;
        }
        unset($r);
        if (!$unavailable) {
            foreach ($rows as &$r) if (!$marked && $r['supplier']===$current && (int)$r['is_buy_source']===1) { $r['current']=true; $marked=true; }
            unset($r);
            if (!$marked) foreach ($rows as &$r) if (!$marked && $r['supplier']===$current) { $r['current']=true; $marked=true; }
            unset($r);
        }
        $rev=q("SELECT id,supplier,supplier_code,brand,url,candidate_product_id,reasons FROM sg_supplier_match_review WHERE status='review' AND (product_id=? OR candidate_product_id=?) ORDER BY id DESC LIMIT 50",[$pid,$pid]);
        foreach($rev as &$r) $r['supplier_name']=ms_name((string)$r['supplier']);
        unset($r);
        json_out(['product'=>['id'=>$pid,'name'=>$p['name'],'sku'=>$p['sku'],'stock_status'=>$p['stock_status'],'avail'=>(string)($m['_sg_avail']??'')],
            'sources'=>$rows,'current'=>!$unavailable && $current!=='' ? ms_name($current) : null,'source_text'=>$src,'review'=>$rev]); return;
    }
    if ($view==='review') {
        $page=max(1,(int)($g['page']??1)); $size=25; $off=($page-1)*$size;
        $reason=trim((string)($g['reason']??'')); $sup=trim((string)($g['supplier']??''));
        $where="r.status='review'"; $args=[];
        if($reason!==''){ $where.=" AND r.reasons LIKE ?"; $args[]='%'.$reason.'%'; }
        if($sup!==''){ $where.=" AND r.supplier = ?"; $args[]=$sup; }
        $total=(int)qv("SELECT COUNT(*) FROM sg_supplier_match_review r WHERE $where",$args);
        $rows=q("SELECT r.*, p.name AS product_name, p.sku AS product_sku, p.brand AS product_brand, p.supplier AS product_supplier,
                        c.name AS candidate_name, c.sku AS candidate_sku
                 FROM sg_supplier_match_review r LEFT JOIN wc_products p ON p.id=r.product_id
                 LEFT JOIN wc_products c ON c.id=r.candidate_product_id
                 WHERE $where ORDER BY r.id DESC LIMIT $size OFFSET $off",$args);
        foreach($rows as &$r){ $r['supplier_name']=ms_name((string)$r['supplier']); $r['product_supplier_name']=ms_name((string)$r['product_supplier']); }
        unset($r);
        $suppliers=q("SELECT supplier, COUNT(*) n FROM sg_supplier_match_review WHERE status='review' GROUP BY supplier ORDER BY n DESC");
        foreach($suppliers as &$s)$s['name']=ms_name((string)$s['supplier']);
        unset($s);
        json_out(['total'=>$total,'page'=>$page,'size'=>$size,'items'=>$rows,'suppliers'=>$suppliers]); return;
    }
    $st=ms_get('state'); $cfg=ms_get('config');
    json_out(['progress'=>ms_progress(),'enabled'=>!empty($cfg['enabled']),'last'=>$st['last']??null,'last_cron'=>$st['last_cron']??null,
        'runs'=>(int)($st['runs']??0),
        'multi'=>(int)qv('SELECT COUNT(*) FROM (SELECT product_id FROM sg_supplier_sources GROUP BY product_id HAVING COUNT(DISTINCT supplier)>=2) t'),
        'review'=>(int)qv("SELECT COUNT(*) FROM sg_supplier_match_review WHERE status='review'")]);
}
function ms_sync(string $method): void {
    $cron=(string)cfg('cron_secret'); $given=(string)preg_replace('/^Bearer\s+/i','',req_header('Authorization'));
    if (!sync_token_ok() && !($cron!=='' && hash_equals($cron,$given))) { err_out('unauthorized',401); return; }
    if ($method==='GET') {
        $after=(int)($_GET['backup_after']??-1);
        if($after>=0){ json_out(['backups'=>q("SELECT * FROM sg_supplier_sync_backups WHERE id > $after ORDER BY id LIMIT 100")]); return; }
        json_out(['config'=>ms_get('config'),'progress'=>ms_progress(),'state'=>ms_get('state')]); return;
    }
    if($method!=='POST'){err_out('Metóda',405);return;}
    $b=body_json(); $action=(string)($b['action']??'');
    if($action==='progress'){
        $p=[];
        foreach(['total','downloaded','processed','created','linked','failed','no_photo'] as $k) if(isset($b[$k])) $p[$k]=max(0,(int)$b[$k]);
        $p['running']=!empty($b['running']); $p['message']=mb_substr((string)($b['message']??''),0,200);
        $p['updated']=gmdate('c'); ms_set('progress',$p);
        json_out(['ok'=>true]);return;
    }
    if($action==='run'){
        @set_time_limit(180);
        $limit=isset($b['limit'])?max(1,min(20,(int)$b['limit'])):null;
        $only=isset($b['product_id'])?max(1,(int)$b['product_id']):null;
        $trigger=in_array($b['trigger']??'',['github','manual'],true)?$b['trigger']:'manual';
        json_out(ms_run($trigger,$limit,!empty($b['dry']),$only,80));return;
    }
    if($action==='rollback'){
        $id=(int)($b['backup_id']??0);
        if(!(int)qv("SELECT GET_LOCK('sg_multi_suppliers_sync',0)")){err_out('Synchronizácia práve beží.',409);return;}
        try{
            $row=q1('SELECT * FROM sg_supplier_sync_backups WHERE id=?',[$id]);
            if(!$row){err_out('Záloha neexistuje.',404);return;}
            if((int)$row['rolled_back']){err_out('Záloha už bola obnovená.',409);return;}
            $before=is_array($row['before_json'])?$row['before_json']:json_decode((string)$row['before_json'],true);
            if(isset($before['product'])){
                $p=wc('products/'.(int)$row['product_id'],'PUT',[],ms_restore_payload($before['product']))['data'];
                upsert_product($p);
            }
            foreach($before['sources']??[] as $s){
                ms_save_source((int)$s['id'],$s);
                exec_sql('UPDATE sg_supplier_sources SET is_buy_source=? WHERE id=?',[(int)$s['is_buy_source'],(int)$s['id']]);
            }
            exec_sql('UPDATE sg_supplier_sync_backups SET rolled_back=1 WHERE id=?',[$id]);
            json_out(['ok'=>true]);return;
        }finally{qv("SELECT RELEASE_LOCK('sg_multi_suppliers_sync')");}
    }
    err_out('Neznáma akcia.',400);
}
