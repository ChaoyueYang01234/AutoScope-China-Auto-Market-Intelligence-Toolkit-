#!/usr/bin/env python3
"""Build a self-contained offline HTML annotation bundle."""
import argparse
import base64
import json
from pathlib import Path


PAGE = r'''<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f6f8;font:14px system-ui,"Microsoft YaHei",sans-serif;color:#202b36}
header{position:sticky;top:0;z-index:2;padding:12px 16px;background:white;border-bottom:1px solid #ccd5df}h1{font-size:20px;margin:0 0 8px}.bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.bar>*{font:inherit;padding:6px 9px;border:1px solid #aebdca;border-radius:4px;background:#fff}.bar button{cursor:pointer;background:#eef5fb}.bar .primary{background:#245b8f;color:white}.stats{color:#657384}
.grid{display:grid;grid-template-columns:repeat(2,minmax(560px,1fr));gap:16px;padding:16px}.card{background:white;border:1px solid #ccd5df;border-radius:5px;overflow:hidden}.card.done{outline:3px solid #72bd78;outline-offset:-3px}.photo{display:block;width:100%;aspect-ratio:4/3;object-fit:contain;background:#e5e9ed;cursor:zoom-in}.meta{padding:9px 11px;border-top:1px solid #ccd5df;line-height:1.5}.fields{display:grid;grid-template-columns:1fr 1fr;gap:7px;padding:0 11px 11px}.fields label{display:flex;flex-direction:column;gap:3px;color:#657384}.fields select,.fields input{width:100%;font:inherit;padding:5px;border:1px solid #b8c5d0;border-radius:3px}.wide{grid-column:1/-1}@media(max-width:1150px){.grid{grid-template-columns:minmax(480px,1fr);overflow-x:auto}}
</style>
<header><h1>__TITLE__</h1><div class="bar"><span id="stats" class="stats"></span><select id="spec"><option value="">全部车款</option></select><select id="status"><option value="">全部状态</option><option value="done">已完成</option><option value="todo">待标注</option></select><input id="search" placeholder="搜索 pic_id / 车款"><button id="csv" class="primary">导出 CSV</button><button id="json">导出 JSON</button><button id="clear">清除本地标注</button></div></header><main id="grid" class="grid"></main>
<script>
const items=__DATA__, labels=__LABELS__;const key='autohome-seat-v1-'+(items[0]?.series_id||'sample');
let storage=null,state={};try{storage=window.localStorage;state=JSON.parse(storage.getItem(key)||'{}')}catch(e){storage=null;state={}}
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const opts=(k,v)=>'<option value="">请选择</option>'+labels[k].map(x=>`<option ${x===v?'selected':''}>${esc(x)}</option>`).join('');
const specs=[...new Set(items.map(x=>x.spec_name||''))];for(const x of specs)spec.insertAdjacentHTML('beforeend',`<option>${esc(x)}</option>`);
function render(){const wanted=spec.value,filter=status.value,q=search.value.toLowerCase(),grid=document.querySelector('#grid');grid.innerHTML='';let shown=0,done=0;
for(const x of items){const a=state[x.picid]||{},ok=!!(a.viewpoint&&a.row_position&&a.legrest_state&&a.zero_gravity_state);if(ok)done++;if(wanted&&x.spec_name!==wanted)continue;if(filter==='done'&&!ok||filter==='todo'&&ok)continue;if(q&&!JSON.stringify(x).toLowerCase().includes(q))continue;shown++;
const c=document.createElement('article');c.className='card '+(ok?'done':'');let fields='';for(const k of ['viewpoint','row_position','legrest_state','zero_gravity_state'])fields+=`<label>${k}<select data-k="${k}">${opts(k,a[k]||'')}</select></label>`;c.innerHTML=`<img class="photo" src="${x.image_data}" alt="pic_id ${esc(x.picid)}"><div class="meta"><b>${esc(x.spec_name)}</b><br>pic_id=${esc(x.picid)} · specid=${esc(x.specid)} · 图库顺序=${esc(x.gallery_order)} · 第${esc(x.gallery_page)}页<br><a href="${esc(x.detail_url)}" target="_blank" rel="noreferrer">打开详情页</a></div><div class="fields">${fields}<label class="wide">标注备注<input data-k="note" value="${esc(a.note||'')}"></label></div>`;
c.querySelectorAll('[data-k]').forEach(el=>el.addEventListener('change',()=>{state[x.picid]=state[x.picid]||{};state[x.picid][el.dataset.k]=el.value;try{storage?.setItem(key,JSON.stringify(state))}catch(e){}render()}));c.querySelector('.photo').onclick=()=>window.open(x.image_data,'_blank');grid.append(c)}stats.textContent=`显示 ${shown}/${items.length} · 已完成 ${done}/${items.length} · ${storage?'浏览器本地自动保存':'当前浏览器禁用本地保存，请及时导出 CSV/JSON'}`}
['spec','status','search'].forEach(id=>document.getElementById(id).addEventListener('input',render));
const merged=()=>items.map(x=>({...x,annotation:state[x.picid]||{}}));const download=(n,t,type)=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([t],{type}));a.download=n;a.click()};
csv.onclick=()=>{const cols=['series_id','specid','spec_name','color_id','picid','gallery_order','gallery_page','thumb','original','detail_url','viewpoint','row_position','legrest_state','zero_gravity_state','note'];const rows=[cols,...merged().map(x=>{const a=x.annotation||{};return cols.map(k=>a[k]??x[k]??'')})];download('座椅标注结果.csv','\ufeff'+rows.map(r=>r.map(v=>'"'+String(v).replaceAll('"','""')+'"').join(',')).join('\n'),'text/csv')};
json.onclick=()=>download('座椅标注结果.json',JSON.stringify(merged(),null,2),'application/json');clear.onclick=()=>{if(confirm('确认清除本浏览器中的标注吗？')){try{storage?.removeItem(key)}catch(e){}location.reload()}};render();
</script>'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest", type=Path)
    ap.add_argument("--images", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--title", default="汽车之家座椅图片标注")
    args = ap.parse_args()
    doc = json.loads(args.manifest.read_text(encoding="utf-8"))
    rows = []
    for raw in doc.get("images", []):
        x = dict(raw)
        p = Path(x.get("local_path") or "")
        if not p.is_file():
            p = args.images / f'{x["picid"]}.jpg'
        if not p.is_file():
            raise SystemExit(f'missing image for picid={x.get("picid")}')
        x["image_data"] = "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode()
        x.pop("local_path", None)
        rows.append(x)
    labels = {
        "viewpoint": ["前排全览","前排3/4斜侧","主驾局部","副驾局部","二排全景","三排全景","尾门向前","门板/按键","座椅功能特写","其它","待人工"],
        "row_position": ["主驾","副驾","二排","三排","多排混合","未知","待人工"],
        "legrest_state": ["展开","收起","未见","不适用","配置与图像矛盾","待人工"],
        "zero_gravity_state": ["呈现","未呈现","只见功能线索","未见","不适用","配置与图像矛盾","待人工"],
    }
    page = PAGE.replace("__TITLE__", args.title).replace("__DATA__", json.dumps(rows, ensure_ascii=False, separators=(",", ":"))).replace("__LABELS__", json.dumps(labels, ensure_ascii=False))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page, encoding="utf-8")
    print(f"wrote={args.out} images={len(rows)} bytes={args.out.stat().st_size}")


if __name__ == "__main__":
    main()
