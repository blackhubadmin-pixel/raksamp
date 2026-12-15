"""Public catalog snapshot. Values stored as hundredths for the demo."""
from pathlib import Path
import json
web=Path(__file__).parent/'web'
cases=json.loads((web/'cases.json').read_text())
gifts=json.loads((web/'gifts.json').read_text())
# Keep existing demo results stable when more pictures become available.
fixed=json.loads((web.parent/'demo_sequences.json').read_text())
indices={g['id']:i for i,g in enumerate(gifts)}
for c in cases:
    assert len(c['pool'])==c['count']
    # Fixed preview sequence, independent of price and account.
    c['sequence']=[c['pool'][i] for i in [c['count']//2,-2,2,-1,1]]
    seq=[indices.get(k) for k in fixed.get(c['key'],[])]
    if len(seq)==5 and all(i in c['pool'] for i in seq):
        c['sequence']=seq
