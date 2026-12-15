"""Public catalog snapshot. Values stored as hundredths for the demo."""
from pathlib import Path
import json
web=Path(__file__).parent/'web'
cases=json.loads((web/'cases.json').read_text())
gifts=json.loads((web/'gifts.json').read_text())

# Independent draws with replacement. A price floor smooths cheap TON denominations.
def weights(case):
    pool=case['pool']
    assert len(pool)==case['count'] and pool
    scale=max(100,case['cost'],sorted(gifts[i]['value'] for i in pool)[len(pool)//2]//3)
    def weight(g):
        penalty=(1, 1.3, 1.9, 3.2, 6)[g['rarity']]
        return max(1,round(1000000 / ((1+g['value']/scale)**1.25*penalty)))
    return [weight(gifts[i]) for i in pool]

for case in cases:
    case['weights']=weights(case)
