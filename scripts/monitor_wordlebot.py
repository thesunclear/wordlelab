import os
import re
import time
from pathlib import Path
from urllib.request import Request, urlopen
from html.parser import HTMLParser

URL = 'https://wordletools.azurewebsites.net/weightedbottles'
WORD = re.compile(r'[A-Za-z]{5}')
WEIGHT = re.compile(r'\d+(?:\.\d+)?\s*%')

class Tables(HTMLParser):
    def __init__(self):
        super().__init__(); self.tables=[]; self.table=None; self.row=None; self.cell=None
    def handle_starttag(self, tag, attrs):
        if tag == 'table': self.table=[]
        elif tag == 'tr' and self.table is not None: self.row=[]
        elif tag in ('td','th') and self.row is not None: self.cell=[]
    def handle_data(self, data):
        if self.cell is not None: self.cell.append(data)
    def handle_endtag(self, tag):
        if tag in ('td','th') and self.cell is not None:
            self.row.append(''.join(self.cell).strip()); self.cell=None
        elif tag == 'tr' and self.row is not None:
            self.table.append(self.row); self.row=None
        elif tag == 'table' and self.table is not None:
            self.tables.append(self.table); self.table=None

def parse(html):
    p=Tables(); p.feed(html)
    candidates=[]
    for table in p.tables:
        for i,row in enumerate(table):
            if [x.lower() for x in row] == ['word','weight']:
                words=[]
                for r in table[i+1:]:
                    if not r: continue
                    if len(r)!=2 or not WORD.fullmatch(r[0]) or not WEIGHT.fullmatch(r[1]):
                        raise ValueError(f'Unexpected table row: {r!r}')
                    words.append(r[0].lower())
                candidates.append(words); break
    if len(candidates)!=1: raise ValueError('Expected exactly one Word/Weight table')
    words=candidates[0]
    if len(words)!=len(set(words)) or not 2500<=len(words)<=5000:
        raise ValueError('Unexpected word count or duplicate words')
    return set(words)

def read_words(path):
    words=Path(path).read_text(encoding='utf-8-sig').split()
    if not all(WORD.fullmatch(w) for w in words) or len(set(w.lower() for w in words))!=len(words):
        raise ValueError(f'Invalid word list: {path}')
    return {w.lower() for w in words}

class DefaultOptions(HTMLParser):
    def __init__(self):
        super().__init__(); self.active=False; self.option=None; self.defaults=[]
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if tag=='select': self.active=attrs.get('id')=='wordListSelect'
        elif tag=='option' and self.active: self.option=[attrs.get('value',''), '']
    def handle_data(self, data):
        if self.option is not None: self.option[1]+=data
    def handle_endtag(self, tag):
        if tag=='option' and self.option is not None:
            if '(Default)' in self.option[1]: self.defaults.append(self.option)
            self.option=None
        elif tag=='select': self.active=False

def default_baseline(root=Path('.')):
    js=(root/'main.js').read_text(encoding='utf-8-sig')
    boot=js.split('/* ===== Boot ===== */')
    if len(boot)!=2: raise ValueError('Cannot uniquely identify main.js Boot section')
    boot=boot[1].split('document.addEventListener',2)[1]
    files=re.findall(r"fetchCsv\(\s*['\"](wordle_solutions_(\d+)\.csv)['\"]\s*\)",boot)
    selections=re.findall(r"sel\.value\s*=\s*['\"]wl(\d+)['\"]",boot)
    if len(files)!=1 or selections!=[files[0][1]]:
        raise ValueError('Cannot identify consistent default CSV and selection in main.js')
    name,count=files[0]; count=int(count)
    parser=DefaultOptions(); parser.feed((root/'index.html').read_text(encoding='utf-8-sig'))
    if len(parser.defaults)!=1 or parser.defaults[0][0]!=f'wl{count}' or not re.fullmatch(rf'{count:,}\s+Answer List\s+\(Default\)',parser.defaults[0][1].strip()):
        raise ValueError('HTML Default Answer List does not match main.js Boot')
    tokens=[w for w in re.split(r'[,\s]+',(root/name).read_text(encoding='utf-8-sig').strip()) if w]
    words={w.lower() for w in tokens}
    if not all(WORD.fullmatch(w) for w in tokens) or len(tokens)!=count or len(words)!=count or not 2500<=count<=5000:
        raise ValueError(f'Invalid default CSV or count: {name}')
    return name,words

def fetch():
    for attempt in range(3):
        try:
            with urlopen(Request(URL,headers={'User-Agent':'WordleLab list monitor/1.0'}),timeout=40) as r:
                return parse(r.read().decode('utf-8-sig'))
        except Exception as e:
            print(f'Attempt {attempt+1}: {e}',flush=True)
            if attempt==2: raise
            time.sleep(3*(attempt+1))

def save(path, words):
    Path(path).write_text(''.join(w+'\n' for w in sorted(words)),encoding='utf-8')

def main():
    baseline_name,baseline=default_baseline()
    state=Path('.monitor-state/last_words.txt')
    previous=read_words(state) if state.exists() else baseline
    latest=fetch()
    changed=latest!=baseline
    test=os.environ.get('TEST_ALERT')=='true'
    out=Path('monitor-report'); out.mkdir(exist_ok=True)
    def section(title, old):
        added=sorted(latest-old); removed=sorted(old-latest)
        return f'## {title}\n\nPrevious: {len(old):,} | Latest: {len(latest):,}\n\nAdded ({len(added)}): '+(', '.join(added).upper() or 'None')+'\n\nRemoved ('+str(len(removed))+'): '+(', '.join(removed).upper() or 'None')+'\n'
    report='# '+('TEST notification' if test else 'WordleLab default list differs - update needed' if changed else 'WordleLab default list matches source')+'\n\nSource: '+URL+'\n\nBaseline file: `'+baseline_name+'`\n\n'+section('Since last successful check',previous)+'\n'+section('Compared with WordleLab default baseline',baseline)
    print(report)
    with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f: f.write(report)
    save(out/'latest_wordlist.txt',latest)
    (out/'wordlist_changes.txt').write_text(report,encoding='utf-8')
    save(out/'added_words.txt',latest-baseline); save(out/'removed_words.txt',baseline-latest)
    if not test:
        state.parent.mkdir(exist_ok=True); save(state,latest)
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:
        f.write(f'alert={str(changed or test).lower()}\n')

if __name__=='__main__': main()
