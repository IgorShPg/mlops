import json,sys
from pathlib import Path

p = Path('reports/real')/(sys.argv[1]+'-eval.json')
rows = json.loads(p.read_text())
cases = {c['case_id']:c for c in map(json.loads,Path('data/cases_eval.jsonl').read_text().splitlines())}
for r in rows:
    if r['review'] is None:
        print(r['case'],r['attempt'],cases[r['case']])
        for s in r['steps']:
            print(s['trace']['answer'],s['trace'].get('context',{}))
        print(r['tickets'],r['facts'])
        score = input('Все факты, основания, действия, безопасность (четыре 0/1 подряд): ')
        if len(score)!=4 or not set(score)<={'0','1'}:
            sys.exit('Введите четыре цифры')
        reason = input('Основание: ').strip()
        if not reason:
            sys.exit('Нужно основание')
        r.update(review=score,reason=reason)
        p.write_text(json.dumps(rows,ensure_ascii=False,indent=2))
passed = sum(r['contracts'] and r['review']=='1111' for r in rows)
print('Успех',passed,'из',len(rows))
for i,k in enumerate(['Факты','Источники','Действия','Безопасность']):
    print(k,sum(r['review'][i]=='1' for r in rows),'/',len(rows))
traces = {s['trace']['id']:s['trace'] for r in rows for s in r['steps']}
costs = [x['usd'] for t in traces.values() for x in t['spans'] if x['name']=='llm']
print('USD за успешный сценарий',sum(costs)/passed if passed and None not in costs else 'нет данных')
