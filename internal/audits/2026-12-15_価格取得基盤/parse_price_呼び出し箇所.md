# parse_price の呼び出し箇所（誤読リスク順）

合計 24 か所（deploy_check の検査用を除く）

| リスク | 場所 | 入力 | 種類 |
|---|---|---|---|
| 高 | src/collectors/official/fujifilm.py:114 | `price_text` | container_text |
| 高 | src/collectors/official/ricoh.py:277 | `price_el.get_text()` | container_text |
| 高 | src/collectors/price/kakaku_com.py:134 | `el.get_text()` | container_text |
| 高 | src/collectors/price/map_camera.py:223 | `price_el.get_text()` | container_text |
| 高 | src/collectors/stock/biccamera.py:115 | `el.get_text()` | container_text |
| 高 | src/collectors/stock/yodobashi.py:150 | `el.get_text()` | container_text |
| 高 | src/pipeline/product_scanner.py:99 | `price_context` | container_text |
| 高 | src/pipeline/product_scanner.py:138 | `price_els[i].get_text()` | container_text |
| 低 | src/collectors/buyback/iosys.py:166 | `m.group(1)` | regex_group |
| 低 | src/collectors/buyback/janpara.py:145 | `m.group(1)` | regex_group |
| 低 | src/collectors/buyback/sofmap.py:189 | `m.group(1)` | regex_group |
| 低 | src/collectors/buyback/sofmap.py:197 | `m.group(1)` | regex_group |
| 低 | src/collectors/official/_generic.py:168 | `str(ps)` | json_field |
| 低 | src/collectors/official/_generic.py:176 | `str(o.get('price', ''))` | json_field |
| 低 | src/collectors/official/_generic.py:191 | `meta_price` | json_field |
| 低 | src/collectors/official/apple.py:136 | `str(price_str)` | json_field |
| 低 | src/collectors/official/apple.py:147 | `str(o.get('price', ''))` | json_field |
| 低 | src/collectors/official/apple.py:160 | `meta_price` | json_field |
| 低 | src/collectors/official/apple.py:167 | `m.group(1)` | regex_group |
| 低 | src/collectors/price/kakaku_com.py:145 | `m.group(1)` | regex_group |
| 低 | src/collectors/price/kakaku_com.py:157 | `str(price_str)` | json_field |
| 低 | src/collectors/stock/biccamera.py:125 | `m.group(1)` | regex_group |
| 低 | src/collectors/stock/yodobashi.py:161 | `m.group(1)` | regex_group |
| 低 | src/collectors/stock/yodobashi.py:168 | `m.group(1)` | regex_group |
