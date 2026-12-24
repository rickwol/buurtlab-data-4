"""Bouwt buurtpakketten voor Buurtlab: per CBS-buurt de BAG-invoer, energielabels en de kaartlagen
(3DBAG-blokvormen LoD1.2, BGT-wegen en -water, bouwruimte uit bestemmingsplannen) in één JSON-bestand.

Het script draait de echte import van Buurtlab in headless Chrome, zodat pakket en live import dezelfde code gebruiken.

Gebruik:
  python3 tools/bouw_pakketten.py --gemeente GM0363 --app ../buurtlab --uit pakketten [--shard 0 --shards 8] [--max-minuten 330]
"""
import argparse,asyncio,json,os,sys,threading,time,urllib.request,functools,http.server,socketserver,datetime,gzip

def buurten(gm):
    url=f"https://api.pdok.nl/cbs/wijken-en-buurten-2025/ogc/v1/collections/buurten/items?f=json&limit=1000&gemeentecode={gm}"
    out=[]
    while url:
        with urllib.request.urlopen(urllib.request.Request(url,headers={'Accept':'application/geo+json'}),timeout=120) as r: d=json.load(r)
        out+= [(f['properties']['buurtcode'],f['properties'].get('buurtnaam','')) for f in d['features']]
        url=next((l['href'] for l in d.get('links',[]) if l['rel']=='next'),None)
    return sorted(set(out))

def serve(map_dir,port):
    h=functools.partial(http.server.SimpleHTTPRequestHandler,directory=map_dir)
    h.log_message=lambda *a:None
    socketserver.ThreadingTCPServer.allow_reuse_address=True
    srv=socketserver.ThreadingTCPServer(('127.0.0.1',port),h);srv.daemon_threads=True
    threading.Thread(target=srv.serve_forever,daemon=True).start();return srv

INIT="window.BUURTLAB_NOPACK=true;window.BUURTLAB_LOD='1.2';window.BUURTLAB_EXPORT=true;"
RUN="""async(code)=>{const $=s=>document.querySelector(s);
 const opt={evm:$('#imp-evm').value,evp:+$('#imp-evp').value||0,pv:+$('#imp-pv').value||0,wp:$('#imp-wp').checked,geo:true};
 const s=await __buurtlab.importBuurt(code,opt);const inp=window.__buurtlab_inputs;
 if(!inp||!inp.vbos.length)return JSON.stringify({leeg:true,vbo:0});
 return JSON.stringify({v:1,code,gebouwd:new Date().toISOString().slice(0,10),lod:'1.2',in:inp,geo:BuurtGeo.dump()})}"""

async def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--gemeente',default='');ap.add_argument('--lijst',default='',help='json {gemeentecode:[buurtcodes]}; met --gemeente alleen die gemeente(n), komma\'s ertussen');ap.add_argument('--app',required=True);ap.add_argument('--uit',required=True)
    ap.add_argument('--shard',type=int,default=0);ap.add_argument('--shards',type=int,default=1)
    ap.add_argument('--max-minuten',type=float,default=330);ap.add_argument('--alleen',default='')
    ap.add_argument('--chrome',default=None);ap.add_argument('--three',default=None,help='lokale three@0.128.0 (alleen voor testen zonder CDN)')
    ap.add_argument('--poort',type=int,default=8790);ap.add_argument('--bestaand',default='',help='map met al gebouwde pakketten (die worden overgeslagen)')
    a=ap.parse_args();os.makedirs(a.uit,exist_ok=True);t0=time.time()
    if a.lijst:
        L=json.load(open(a.lijst));lijst=[(c,g) for g in (a.gemeente.split(',') if a.gemeente else sorted(L)) for c in L[g]]
    else: lijst=buurten(a.gemeente)
    lijst=[b for b in lijst if not a.alleen or b[0] in a.alleen.split(',')]
    if a.bestaand: lijst=[b for b in lijst if not os.path.exists(os.path.join(a.bestaand,b[0]+'.json.gz'))] # dan is het werk gelijk verdeeld
    mijn=[b for k,b in enumerate(lijst) if k%a.shards==a.shard]
    print(f'{len(lijst)} buurten in {a.gemeente or a.lijst}; shard {a.shard}/{a.shards}: {len(mijn)}',flush=True)
    serve(os.path.abspath(a.app),a.poort)
    from playwright.async_api import async_playwright
    log={'ok':[],'leeg':[],'fout':{}}
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path=a.chrome,args=['--use-angle=swiftshader','--enable-unsafe-swiftshader','--ignore-gpu-blocklist'])
        for code,naam in mijn:
            f=os.path.join(a.uit,code+'.json.gz')  # gecomprimeerd opgeslagen: ~5x kleiner (GitHub Pages max. 1 GB)
            if os.path.exists(f) or (a.bestaand and os.path.exists(os.path.join(a.bestaand,code+'.json.gz'))): continue
            if (time.time()-t0)/60>a.max_minuten: print('tijdbudget op; stop',flush=True);break
            ctx=await b.new_context();pg=await ctx.new_page();await pg.add_init_script(INIT)
            if a.three:
                async def three(route):
                    fn=a.three+('/build/three.min.js' if 'three.min.js' in route.request.url else '/examples/js/controls/OrbitControls.js')
                    await route.fulfill(path=fn,content_type='application/javascript')
                await pg.route('**/three.min.js',three);await pg.route('**/OrbitControls.js',three)
            await pg.route('**/leaflet*',lambda r:r.abort());await pg.route('**/fonts.g*/**',lambda r:r.abort())
            t1=time.time()
            try:
                await pg.goto(f'http://127.0.0.1:{a.poort}/index.html');await pg.wait_for_function("!document.getElementById('loading')",timeout=120000)
                txt=await asyncio.wait_for(pg.evaluate(RUN,code),timeout=900)
                d=json.loads(txt)
                if d.get('leeg'): log['leeg'].append(code);print(f'{code} {naam}: geen gebouwen',flush=True)
                else:
                    with gzip.open(f,'wt',compresslevel=9) as fh: fh.write(txt)
                    log['ok'].append(code)
                    g=d['geo'];print(f"{code} {naam}: {len(txt)/1e6:.2f} MB ({os.path.getsize(f)/1e6:.2f} MB gz), {len(d['in']['vbos'])} vbo, {len(g['p'])} panden, {time.time()-t1:.0f} s{' ('+g['info']['msg']+')' if g['info'].get('msg') else ''}",flush=True)
            except Exception as e:
                log['fout'][code]=str(e)[:300];print(f'{code} {naam}: FOUT {str(e)[:200]}',flush=True)
            await ctx.close()
        await b.close()
    json.dump(log,open(os.path.join(a.uit,f'_log_{(a.gemeente or "lijst")[:40]}_{a.shard}.json'),'w'),indent=1)
    print('klaar:',len(log['ok']),'ok,',len(log['leeg']),'leeg,',len(log['fout']),'fout',flush=True)

asyncio.run(main())
