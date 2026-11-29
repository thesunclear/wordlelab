#!/usr/bin/env python3
"""Create NYT-only Wordle answer previews. Never modifies repository files."""
import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

START = dt.date(2021, 6, 19)  # Wordle puzzle #0
NYT = 'https://www.nytimes.com/svc/wordle/v2/{date}.json'


def get_json(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'WordleLab-history-verifier/1.0', 'Accept': 'application/json'})
    with urllib.request.urlopen(request, timeout=18) as response:
        return json.load(response)


def valid_record(number, date, word):
    if not isinstance(number, int) or isinstance(number, bool) or not isinstance(word, str):
        raise ValueError('Invalid puzzle number or word')
    parsed = dt.date.fromisoformat(date)
    if number != (parsed - START).days or not re.fullmatch(r'[A-Za-z]{5}', word):
        raise ValueError(f'Invalid puzzle/date/word: {number} {date} {word}')
    return (number, date, word.upper())


def parse_existing(path):
    records = set()
    by_day = defaultdict(set)
    duplicates = []
    for line_no, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 3:
            raise ValueError(f'Invalid TXT line {line_no}: {line!r}')
        number, word, short_date = parts
        date = dt.datetime.strptime(short_date, '%m/%d/%y').date().isoformat()
        record = valid_record(int(number), date, word)
        if record in records:
            duplicates.append((line_no, record))
        records.add(record)
        by_day[date].add(record[2])
    return records, by_day, duplicates


def nyt_record_once(date):
    data = get_json(NYT.format(date=date))
    if data.get('print_date') != date:
        raise ValueError('NYT print_date mismatch')
    return valid_record(data['days_since_launch'], date, data['solution'])


def nyt_record(date):
    for attempt in range(1, 4):
        try:
            return nyt_record_once(date)
        except Exception as exc:
            if attempt == 3:
                raise
            print(f'RETRY {date}: attempt {attempt}/3 failed: {exc}', flush=True)
            time.sleep(2 * attempt)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--days', type=int, default=30)
    parser.add_argument('--output-dir', help='Write proposed TXT and a JSON report here, never to the repository')
    parser.add_argument('--file', default='previous_answers.txt')
    parser.add_argument('--end-date', help='YYYY-MM-DD, for repeatable offline tests')
    parser.add_argument('--fixture', help='JSON fixture for offline tests; never used in scheduled workflow')
    args = parser.parse_args()
    if not 1 <= args.days <= 180:
        parser.error('--days must be between 1 and 180')
    end = dt.date.fromisoformat(args.end_date) if args.end_date else dt.datetime.now(ZoneInfo('America/New_York')).date()
    start = max(START, end - dt.timedelta(days=args.days - 1))
    records, by_day, duplicates = parse_existing(Path(args.file))
    print(f'WORDLELAB DRY RUN | {start} to {end} | existing={len(records)} | duplicate TXT lines={len(duplicates)}')
    if duplicates:
        for line, record in duplicates:
            print(f'EXISTING_DUPLICATE line={line} record={record}')

    fixture = json.loads(Path(args.fixture).read_text()) if args.fixture else None

    additions, conflicts, errors, matched = [], [], [], 0
    skipped = 0
    date = start
    while date <= end:
        key = date.isoformat()
        if by_day.get(key):
            skipped += 1
            print(f'SKIP {key}: already stored {sorted(by_day[key])}')
            date += dt.timedelta(days=1)
            continue
        try:
            primary = (valid_record((date - START).days, key, fixture['nyt'][key])
                       if fixture is not None and key in fixture['nyt'] else
                       (_ for _ in ()).throw(KeyError('fixture missing date')) if fixture is not None else nyt_record(key))
        except Exception as exc:
            errors.append((key, str(exc)))
            print(f'ERROR {key}: {exc}')
            date += dt.timedelta(days=1)
            continue
        if primary in records:
            matched += 1
            print(f'EXISTS {key} #{primary[0]} {primary[2]}')
        elif by_day[key]:
            conflicts.append((key, primary[2], sorted(by_day[key]), 'existing differs'))
            print(f'REVIEW {key}: NYT={primary[2]} existing={sorted(by_day[key])}')
        else:
            additions.append(primary)
            print(f'PROPOSE {key} #{primary[0]} {primary[2]} (NYT)')
        date += dt.timedelta(days=1)

    if args.output_dir:
        output = Path(args.output_dir)
        output.mkdir(parents=True, exist_ok=True)
        # Preserve all existing records, including legitimate multi-answer puzzles.
        # Only NYT answers for missing dates are proposed for addition.
        proposed = records | set(additions)
        lines = [
            f"{number}\t{word}\t{dt.date.fromisoformat(date):%m/%d/%y}"
            for number, date, word in sorted(proposed)
        ]
        (output / 'previous_answers.txt').write_text(
            '\n'.join(lines) + '\n', encoding='utf-8'
        )
        report = {
            'mode': 'PREVIEW_ONLY',
            'source': 'NYT',
            'range': {'start': start.isoformat(), 'end': end.isoformat()},
            'existing_records': len(records),
            'skipped_existing_dates': skipped,
            'proposed_additions': [
                {'number': n, 'date': d, 'word': w} for n, d, w in additions
            ],
            'review': [
                {'date': d, 'nyt_word': w, 'other_words': other, 'reason': reason}
                for d, w, other, reason in conflicts
            ],
            'fetch_errors': [{'date': d, 'error': err} for d, err in errors],
            'existing_duplicate_lines': len(duplicates),
            'note': 'Existing dates are not rechecked against NYT. Proposals are not committed by this script.'
        }
        (output / 'verification_report.json').write_text(
            json.dumps(report, indent=2) + '\n', encoding='utf-8'
        )
        print(f'PREVIEW FILES: {output}')
    print(f'SUMMARY skipped={skipped} matched={matched} proposed={len(additions)} review={len(conflicts)} fetch_errors={len(errors)}')
    print('PREVIEW ONLY: repository files unchanged; no commits made')
    # Nonzero exit signals the operator to inspect the run; it never changes files.
    return 1 if conflicts or errors or duplicates else 0


if __name__ == '__main__':
    sys.exit(main())
