"""Offline thresholds, weighted intervals and real server draws. No user DB."""
import json,os,subprocess
from unittest.mock import patch
os.environ.update(DB_PATH=':memory:', BOT_TOKEN='')
import main
from catalog import gifts,cases,web

# Each discrete interval is contiguous and accessible at both boundaries.
count=0
for c in cases:
    prev=0
    weights=main.CASE_ODDS['medium'][c['key']]
    for i,w in zip(c['pool'],weights):
        if w==0:
            assert main.free_case(c) and gifts[i]['type']!='TON'
            continue
        assert w>0
        with patch.object(main.secrets,'randbelow',side_effect=[prev,prev+w-1]):
            assert main.draw(c)==main.draw(c)==i
        count+=1
        prev+=w
    assert prev==sum(weights)
print(count,'case positions checked')

# Test the production browser formula for every possible price pair.
js=(web/'app.js').read_text()
fn=js[js.index('function baseUpgradeBp'):js.index('function upgrade(){')]
values=[g['value'] for g in gifts]
server=[main.upgrade_bp(a,b,mode) if 1900<=main.base_upgrade_bp(a,b)<=7500 else 0 for mode in main.RTP_MODES for a in values for b in values if 0<a<b]
code=fn+'\nconst values='+json.dumps(values)+''';
let out=[],rtp={upgrades:'medium'}
for(const mode of ['low','medium','high']){rtp.upgrades=mode;for(const a of values)for(const b of values)if(a>0&&a<b)out.push(upgradeBp(a,b))}
console.log(JSON.stringify(out))'''
assert json.loads(subprocess.check_output(['node','-e',code]))==server
print(len(server),'valid ordered pairs match')
assert main.upgrade_bp(635,1058)==5700 and main.upgrade_bp(1058,1906)==5300
for mode in main.RTP_MODES:
    for source,goal in ((1,100000),(999,1000)):
        try: main.upgrade_bp(source,goal,mode)
        except ValueError: pass
        else: raise AssertionError('Accepted out-of-range pair')
for a in values:
    for b in values:
        if 0<a<b and 1900<=main.base_upgrade_bp(a,b)<=7500:
            low,medium,high=(main.upgrade_bp(a,b,m) for m in main.RTP_MODES)
            assert 1900<=low<=medium<=high<=7500
assert all(p==0 or 1900<=p<=7500 for p in server)
a,b=next((i,j) for i,g in enumerate(gifts) for j,h in enumerate(gifts) if g['type']==h['type']=='GIFT' and 0<values[i]<values[j] and 1900<=main.base_upgrade_bp(values[i],values[j])<=7500)
bp=main.upgrade_bp(values[a],values[b])
for ticket in (0,bp-1,bp,9999):
    s=main.fresh()
    s['bag']={'a':a}
    payload=dict(op='upgrade',ids=['a'],target=b,chanceBp=bp)
    with patch.object(main.secrets,'randbelow',return_value=ticket) as draw:
        ids=main.change(s,payload)
        draw.assert_called_once_with(10000)
    assert bool(ids)==(ticket<bp)
    assert list(s['bag'].values())==([b] if ids else [])
    assert s['balance']==50000
    try:main.change(s,payload)
    except ValueError:pass
    else:raise AssertionError('Reused consumed item')
s=main.fresh()
s['bag']={'a':a}
try:
    main.change(s,dict(payload,chanceBp=10000))
    raise AssertionError('Accepted tampered probability')
except ValueError:pass
assert s['bag']=={'a':a}
assert len({main.draw(cases[2]) for _ in range(500)})>1
print('Boundary and randomness checks passed')
