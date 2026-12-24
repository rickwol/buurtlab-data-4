"""Schrijft pakketten/index.json: per buurtcode naam, gemeente, grootte en bouwdatum."""
import json,os,sys,gzip
d=sys.argv[1] if len(sys.argv)>1 else 'pakketten';idx={}
for f in sorted(os.listdir(d)):
    if not f.endswith('.json.gz'): continue
    j=json.load(gzip.open(os.path.join(d,f),'rt'));b=(j.get('in') or {}).get('buurt',{}).get('properties',{})
    idx[j['code']]={'naam':b.get('buurtnaam'),'gemeente':b.get('gemeentenaam'),'kB':round(os.path.getsize(os.path.join(d,f))/1000),'gebouwd':j.get('gebouwd')}
json.dump(idx,open(os.path.join(d,'index.json'),'w'),ensure_ascii=False,separators=(',',':'))
print(len(idx),'pakketten,',round(sum(v['kB'] for v in idx.values())/1000,1),'MB')
