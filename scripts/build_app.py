"""Build the app page. mode=inline embeds data (Claude artifact); mode=fetch loads data/*.json (GitHub Pages)."""
import json, sys
tpl, mode, out = sys.argv[1], sys.argv[2], sys.argv[3]
t = open(tpl).read()
if mode == "inline":
    d = json.dumps(json.load(open(sys.argv[4])), separators=(",", ":"))
    a = json.dumps(json.load(open(sys.argv[5])), separators=(",", ":"))
    boot = f"run({d},{a},null);"
else:
    boot = ("Promise.all(['data/summary.json','data/analysis.json','data/details.json'].map((u,i)=>fetch(u,{cache:'no-cache'}).then(r=>{if(!r.ok){if(i===2)return null;throw new Error(u+' '+r.status)}return r.json()})).concat([fetch('config.json',{cache:'no-cache'}).then(r=>r.ok?r.json():{}).catch(()=>({}))]))"
            ".then(([d,a,dt,cfg])=>run(d,a,dt,cfg)).catch(e=>{document.querySelector('main').insertAdjacentHTML('afterbegin','<p class=\"wrap\" style=\"padding:24px 0\">Could not load the data yet. If this is a new setup, run the Refresh data workflow once.</p>');console.error(e)});")
t = t.replace("/*BOOT*/", boot)
open(out, "w").write(t)
