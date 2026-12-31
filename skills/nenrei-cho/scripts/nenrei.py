"""年齢帳の検算、HTML生成、端末からの取り込み。"""
import argparse
import json
import re
import sys
import zlib
from datetime import date
from pathlib import Path


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "項目が重複しています")
    return obj


def identifier(s):
    return isinstance(s, str) and re.fullmatch('[a-zA-Z0-9_-]{1,64}', s)


GRADE = ['0歳児', '1歳児', '2歳児', '年少', '年中', '年長', '小1', '小2', '小3',
         '小4', '小5', '小6', '中1', '中2', '中3', '高1', '高2', '高3']


def calc(p, t):
    """画面と同じ計算を行い、年齢・学年を表示文字列で返す。"""
    require(isinstance(t, date), '計算日は日付で指定してください')

    def fiscal_year(d):
        return d.year if d.month >= 4 else d.year - 1

    def age_at(born, on):
        return on.year - born.year - ((on.month, on.day) < (born.month, born.day))

    def cohort(born):
        return born.year if (born.month, born.day) >= (4, 2) else born.year - 1

    def grade_name(lo, hi):
        a = GRADE[lo] if 0 <= lo < len(GRADE) else ''
        b = GRADE[hi] if 0 <= hi < len(GRADE) else ''
        if lo == hi:
            return a or None
        parts = [value for value in (a, b) if value]
        return '〜'.join(parts) if parts else None

    if 'b' in p:
        born = date.fromisoformat(p['b'])
        age = age_at(born, t)
        grade = GRADE[fiscal_year(t) - cohort(born) - 1] if 0 <= fiscal_year(t) - cohort(born) - 1 < len(GRADE) else None
        return (str(age) if age >= 0 else None), grade
    if 'ym' in p:
        year, month = map(int, p['ym'].split('-'))
        hi = t.year - year - (1 if t.month < month else 0)
        lo = hi - 1 if t.month == month else hi
        age = '{}〜{}'.format(max(lo, 0), hi) if max(lo, 0) != hi else str(hi)
        c1 = year - 1 if month <= 4 else year
        c2 = year - 1 if month < 4 else year
        return age, grade_name(fiscal_year(t) - c2 - 1, fiscal_year(t) - c1 - 1)
    if 'g' in p:
        asked = date.fromisoformat(p['asked'])
        cy = fiscal_year(asked) - p['g'] - 1
        k = fiscal_year(t) - cy - 1
        lo = age_at(date(cy + 1, 4, 1), t)
        hi = age_at(date(cy, 4, 2), t)
        age = '{}〜{}'.format(lo, hi) if lo != hi else str(lo)
        return age, GRADE[k] if 0 <= k < len(GRADE) else None
    # 月日だけ、または情報がまだない場合は年齢・学年を出さない。
    return None, None


def validate(book):
    require(type(book) is dict and set(book) == {'book', 'families', 'people'}
            and identifier(book['book']) and len(book['book']) >= 8, '帳の形式か識別子が違います')
    families = set()
    for key in ('families', 'people'):
        rows = book[key]
        require(type(rows) is list, '家と人は配列で指定してください')
        seen = set()
        for i, row in enumerate(rows, 1):
            err = '{}の{}件目'.format('家' if key == 'families' else '人', i)
            require(type(row) is dict and identifier(row.get('id')) and row['id'] not in seen, err+'のIDが不正か重複しています')
            seen.add(row['id'])
            if key == 'people' and row.get('n'):
                err = '「{}」'.format(row['n'])
            for k, v in row.items():
                if k not in ('g', 'color'):
                    require(isinstance(v, str) and '\r' not in v and '\x00' not in v
                            and (k == 'memo' or '\n' not in v), err+'の項目「{}」の値「{}」は文字列で入力し、メモ以外は改行を除いてください'.format(k,v))
                    v.encode('utf8')
            if key == 'families':
                require(set(row) - {'color', 'reading'} == {'id', 'name'} and row['name'].strip(), err+'の家名が必要です')
                if 'color' in row:
                    require(type(row['color']) is int and 0 <= row['color'] <= 3, err+'のcolorは0〜3の整数にしてください')
                families.add(row['id'])
                continue
            require(row.get('n','').strip() and row.get('f') in families, err+'の名前か家を確認してください')
            err = '「{}」'.format(row['n'])
            fields = set(row) - {'n','id','f','reading','memo','group'}
            require(fields in ({'g','asked'}, {'ym'}, {'b'}, {'md'}, set()), err+'の項目「{}」の値「{}」を確認してください。日付は1種類まで、学年と聞いた日は対で入れます'.format(
                        '、'.join(sorted(fields)), '、'.join(str(row[k]) for k in sorted(fields))))
            if not fields:
                continue
            if 'g' in row:
                require(type(row['g']) is int and 0 <= row['g'] <= 17, '「{}」の学年「{}」は0〜17で指定してください'.format(row['n'], row['g']))
            raw = ('2000-'+row['md'] if 'md' in row else row['ym']+'-01' if 'ym' in row
                   else row.get('asked') or row.get('b',''))
            field = '聞いた日' if 'g' in row else next(iter(fields))
            value = row['asked'] if 'g' in row else row[field]
            label = '「{}」の項目「{}」に入っている値「{}」'.format(row['n'], {'ym':'生まれた年月','md':'月日','b':'誕生日'}.get(field,field), value)
            require(re.fullmatch('[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}', raw), label+'は日付の形が違います')
            try:
                d = date.fromisoformat(raw)
            except ValueError:
                y, m, day = map(int, raw.split('-'))
                if not 1 <= m <= 12:
                    raise ValueError(label+'の月は1〜12で指定してください')
                raise ValueError(label+'は無効です。{}{}月{}日がありません'.format(
                    '' if 'md' in row else str(y)+'年には', m, day))
            require('md' in row or d <= date.today(), label+'は未来の日付です')
    return book


def parse(text):
    return validate(json.loads(text, object_pairs_hook=unique))


def build(book):
    template = (Path(__file__).resolve().parents[1]/'assets/page.html').read_text(encoding='utf8')
    assert template.count('__BOOK__') == 1
    return template.replace('__BOOK__', json.dumps(validate(book)).replace('<', r'\u003c'))


def apply(book, text):
    # 本文のメモに区切り文字自体を書いても1帳として読み戻せるようにする。
    match = re.search(r'\[年齢帳 v1\]\r?\n([^\r\n]+)\r?\n\[おわり ([0-9a-f]{8})\]', text)
    outside = text[:match.start()] + text[match.end():] if match else text
    starts = re.findall(r'\[年齢帳 v1\]', outside)
    ends = re.findall(r'\[おわり [0-9a-f]{8}\]', outside)
    require(not starts and not ends, '貼った文に年齢帳が1つだけあるか確認してください')
    require(match and '%08x' % zlib.crc32(match[1].encode('utf8')) == match[2],
            'コピーが途中で切れているか、内容が変わっています。全文をコピーし直してください')
    new = parse(match[1])
    require(new['book'] == book['book'], '別の帳です')
    return new


def main():
    class JapaneseParser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, 'コマンドとファイルの指定を確認してください。\n')

    cli = JapaneseParser(description=__doc__)
    commands = cli.add_subparsers(required=True, dest='cmd')
    for cmd in ('check', 'build', 'apply'):
        sub = commands.add_parser(cmd)
        sub.add_argument('source', type=Path)
        if cmd == 'apply':
            sub.add_argument('copy', type=Path)
        if cmd != 'check':
            sub.add_argument('out', type=Path)
    try:
        a = cli.parse_args()
        book = parse(a.source.read_text(encoding='utf-8-sig'))
        original = book
        if a.cmd == 'apply':
            book = apply(book, a.copy.read_text(encoding='utf-8-sig'))
        if a.cmd != 'check':
            result = build(book) if a.cmd == 'build' else json.dumps(book, ensure_ascii=False, indent=2)
            with a.out.open('x', encoding='utf8') as output:
                output.write(result)
        print('検算済み {}家・{}人'.format(len(book['families']), len(book['people'])))
        for home in book['families']:
            if home.get('reading', '').strip() and not re.search(r'.家\s*([（(][^（(]*[)）])?\s*$', home['name']):
                print('確認: 家「{}」は名前が「○○家」の形でないため、名字とよみがなが画面に出ません'.format(home['name']))
        if a.cmd == 'check':
            for person in book['people']:
                age, grade = calc(person, date.today())
                unknown = 'まだ分からない、' if not any(k in person for k in ('b', 'ym', 'md', 'g')) else ''
                print('{}: {}年齢{}、学年{}'.format(
                    person['n'], unknown, age if age is not None else '―', grade or '―'))
        elif a.cmd == 'apply':
            before = {p['id']: p for p in original['people']}
            after = {p['id']: p for p in book['people']}
            for person in book['people']:
                old = before.get(person['id'])
                if old is None:
                    print('足された: {}'.format(person['n']))
                elif old != person:
                    labels = {'n': '名前', 'f': '家', 'b': '誕生日', 'ym': '年月',
                              'md': '月日', 'g': '学年', 'asked': '聞いた日',
                              'reading': 'よみがな', 'memo': 'メモ', 'group': 'グループ'}
                    changed = [labels.get(key, key) for key in sorted(set(old) | set(person))
                               if old.get(key) != person.get(key)]
                    print('直された: {}（{}）'.format(person['n'], '・'.join(changed)))
            for person in original['people']:
                if person['id'] not in after:
                    print('消えた: {}'.format(person['n']))
            old_homes = {f['id']: f for f in original['families']}
            homes = {f['id']: f for f in book['families']}
            for key, home in homes.items():
                if key not in old_homes:
                    print('足された家: '+home['name'])
                elif old_homes[key]['name'] != home['name']:
                    print('直された家: '+old_homes[key]['name']+' → '+home['name'])
                elif old_homes[key].get('reading', '') != home.get('reading', ''):
                    print('直された家: {}（名字のよみがな）'.format(home['name']))
            for key in old_homes.keys()-homes.keys():
                print('消えた家: '+old_homes[key]['name'])
            if [k for k in homes if k in old_homes] != [k for k in old_homes if k in homes]:
                print('直された: 家の並び順')
            if set(before) - set(after) or any(k in after and after[k] != p for k, p in before.items()):
                print('確認: コピー文が古いと、後から足した人が消え、後から直した所が元に戻ります。'
                      '「消えた」「直された」が本人の画面での操作か確かめ、違うものがあれば、この結果を使わず本人に聞いてください')
    except FileExistsError:
        cli.exit(2, '同名のファイルがあります。別の保存先を指定してください。\n')
    except (ValueError, OSError) as e:
        print('エラー: {}'.format(str(e)), file=sys.stderr)
        raise SystemExit(2)


if __name__ == '__main__':
    main()
