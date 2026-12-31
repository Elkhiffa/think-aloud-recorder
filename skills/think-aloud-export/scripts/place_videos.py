"""把操作记录视频作为附件放进已写好的 POPO 表格：表格只显示文件名，点开全屏播放。

POPO 的表格接口写不出附件卡片（照原样写回也只显示文字），网页上把文件拖进单元格才行。所以这里用 ego 浏览器：
键盘选中目标格，再模拟把文件拖进去，不弹系统文件窗口。文件落在当前选中的格子，所以每放一个都回读整张表：
本批任何一张卡片落在它自己目标格以外的格子，说明按键选格在这张表上不可靠，立即停下，不继续往下放，免得整批错行。
一个视频到时没落下，等一会儿重开页面再放一次；仍没落下就记为没放上，接着放下一个。环境不可用（没有 ego、ego 起不来、
表格读不了、连续两个视频重试后都没落下）时不再逐个试，剩下的全部列为没放上并写明原因。
视频都已按编号存好，没放上的由用户手动拖进去。

用法："$PY" -B -X utf8 place_videos.py <videos.json> --doc <docId> --work <工作目录> [--manual]
videos.json：[{"row": 行号（从 0 起）, "col": 列号（从 0 起）, "file": "本地 mp4 路径"}]，按表里的先后排，编号照这个顺序。
输出 JSON：folder（按编号存好的视频）、placed、skipped（目标格已有内容）、failed（所有没放上的，含没来得及试的，都带原因），
stopped（因落错格或环境不可用而停下时的原因，没停为 null），stray（本批卡片出现在目标格以外的位置，需要用户删掉）。
行号列号都从 1 起，和表里看到的一致。
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from read_table import popo  # noqa: E402

PREFIX = '操作记录录屏'
UPLOAD_SECONDS = 90
POLL_SECONDS = 3
# Before the second try: lets a slow upload from the first try finish and show up, so it isn't dropped twice.
RETRY_WAIT = 10
# Two videos in a row that still don't land after their retry: the page or the login is the problem, not the files.
FAILED_IN_A_ROW = 2
# POPO draws the worksheet inside a frame from this site, so the outer page has no grid of its own.
SHEET_FRAME = 'https://office.netease.com'
SHEET_SECONDS = 30
# The browser round reports why it stopped with one of these words; the words shown to the user are fixed here, because
# ego's own output can contain private document data.
REASONS = {
    'TA_LEFT_SHEET': '浏览器没有停在这张表的页面上，多半是 ego 里还没登录 POPO。请在 ego 里打开这张表，确认能看到内容再重试',
    'TA_NO_SHEET': f'页面打开了，但 {SHEET_SECONDS} 秒内没有显示出表格。可能是网络慢、没有这张表的权限，或 POPO 页面改版；请先在 ego 里打开这张表看看',
}


def video_name(number):
    """Short on purpose: the cell shows the name cut to the column width and cannot wrap, so the fixed part must say what it is."""
    return f'{PREFIX}{number:02d}.mp4'


def attachment_name(cell):
    if not cell or cell.get('cellType') != 'attachment':
        return None
    return cell['value']['richText'][0]['style']['e']['attachment']['name']


def plan(jobs, cells):
    """Number every video in order, and set aside targets that already hold something so nothing gets overwritten."""
    filled = {(cell['row'], cell['col']): attachment_name(cell) for cell in cells if cell.get('value') not in (None, '')}
    ready, skipped, done = [], [], []
    for number, job in enumerate(jobs, 1):
        item = dict(job, name=video_name(number))
        where = (job['row'], job['col'])
        (ready if where not in filled else done if filled[where] == item['name'] else skipped).append(item)
    return ready, skipped, done


def script(url, job, path, first, *, space='think aloud export', create=None):
    """One ego round. Only drop inside a visible worksheet in the intended document."""
    arrows = f"for (let i = 0; i < {job['row']}; i++) await page.keyboard.press('ArrowDown');\nfor (let i = 0; i < {job['col']}; i++) await page.keyboard.press('ArrowRight');"
    opening = f"await page.goto({json.dumps(url)});\n" if first else ''
    action = 'createTaskSpace' if (first if create is None else create) else 'useTaskSpace'
    return f"""const task = await {action}({json.dumps(space)});
const page = task.page("p1");
{opening}const expected = {json.dumps(url)};
function sheetPoint(url) {{
  const target = new URL(url);
  const current = new URL(location.href);
  if (current.origin !== target.origin || current.pathname !== target.pathname) return null;
  const grids = [...document.querySelectorAll('[role=grid],canvas,iframe')].filter(grid => {{
    if (grid.tagName !== 'IFRAME') return true;
    try {{ return new URL(grid.src).origin === {json.dumps(SHEET_FRAME)}; }} catch {{ return false; }}
  }});
  let best = null;
  for (const grid of grids) {{
    const rect = grid.getBoundingClientRect();
    const left = Math.max(0,rect.left), top = Math.max(0,rect.top);
    const w = Math.min(innerWidth,rect.right)-left, h = Math.min(innerHeight,rect.bottom)-top;
    if (w < innerWidth * .4 || h < innerHeight * .3 || (best && best.area >= w*h)) continue;
    for (const [dx,dy] of [[.8,.7],[.6,.5],[.4,.6]]) {{
      const x = Math.floor(left+w*dx), y = Math.floor(top+h*dy);
      const hit = document.elementFromPoint(x,y);
      if (!hit || !grid.contains(hit) || hit.closest('button,a,input,textarea,[role=dialog],[contenteditable=true]')) continue;
      best = {{ x, y, area:w*h, frame:grid.tagName === 'IFRAME' }};
      break;
    }}
  }}
  return best;
}}
// The frame appears before its worksheet does, and keys pressed in between are lost. The page cannot look inside the
// frame, but a snapshot can: wait until the grid is in it and nothing changes between two looks.
async function drawn(found) {{
  const text = await page.snapshot();
  if (!found.frame) return text;
  const line = text.split('\\n').find(l => /\\biframe @\\d+/.test(l) && l.includes({json.dumps(SHEET_FRAME)}));
  if (!line) return null;
  const inside = await page.snapshot({{ scope: "subtree", root: line.match(/@\\d+/)[0] }});
  return /^\\s*canvas\\b/m.test(inside) ? inside : null;
}}
let point = null, before = null;
const deadline = Date.now() + {SHEET_SECONDS * 1000};
while (true) {{
  const found = await page.evaluate(sheetPoint, expected);
  const now = found && await drawn(found);
  if (now && (!found.frame || now === before)) {{ point = found; break; }}
  before = now;
  if (Date.now() > deadline) break;
  await new Promise(resolve => setTimeout(resolve, 1000));
}}
if (!point) {{
  const here = new URL(await page.evaluate(() => location.href)), there = new URL(expected);
  throw Error(here.origin === there.origin && here.pathname === there.pathname ? "TA_NO_SHEET" : "TA_LEFT_SHEET");
}}
await page.mouse.click(point.x, point.y, {{ label: "focus the worksheet grid" }});
await page.keyboard.press("Control+Home");
{arrows}
const current = await page.evaluate(sheetPoint, expected);
if (!current) throw Error("worksheet no longer visible");
const data = {{ items: [], files: [{json.dumps(str(path))}], dragOperationsMask: 1 }};
for (const type of ["dragEnter", "dragOver", "drop"]) {{
  await page.cdp("Input.dispatchDragEvent", {{ type, x: current.x, y: current.y, data }});
}}
"""


def read_cells(doc):
    # The sheet service now and then answers 操作失败 to a valid command; the same call goes through on retry.
    for attempt in range(4):
        try:
            return popo('doc_execute_table', docId=doc, command={'type': 'workbook.getFullData', 'payload': {}})['sheets'][0]['cells']
        except SystemExit:
            if attempt == 3:
                raise
            time.sleep(3)


class Unavailable(Exception):
    """The environment cannot place any video: no ego, ego cannot start, or the sheet cannot be read."""


class Stop(Exception):
    """A card of this batch is out of place: stop placing."""


def entry(item, reason=None):
    row = dict(row=item['row'] + 1, col=item['col'] + 1, name=item['name'])
    return dict(row, reason=reason) if reason else row


def strays(cells, items):
    """This batch's cards anywhere but their own target. A drop lands in whatever cell is selected, so one of these means
    keyboard selection is off on this sheet (or a slow upload landed later), and the next drop could land in the wrong row too."""
    found = []
    targets = {item['name']: (item['row'], item['col']) for item in items}
    for cell in cells:
        name = attachment_name(cell)
        if name not in targets:
            continue
        where = (cell['row'], cell['col'])
        if where != targets[name]:
            found.append(dict(row=where[0] + 1, col=where[1] + 1, name=name, target_row=targets[name][0] + 1))
    return found


def look(cells, item):
    """Whether this video's card sits in its target cell."""
    return any((cell['row'], cell['col']) == (item['row'], item['col']) and attachment_name(cell) == item['name'] for cell in cells)


def place_all(ready, items, drop, read, wait=time.sleep, *, skipped=None):
    """Place each ready video; one that won't land is retried once and then left for the user, and the run goes on.

    drop(item, fresh) runs one ego round (fresh reopens the page) and returns the tail of ego's output; read() returns
    the sheet's cells. Either raises Unavailable when the environment is down. items is every numbered video in the
    batch, for the stray check. Returns (placed, failed, stopped, stray)."""
    placed, failed = [], []  # failed holds (item, reason) until the end
    skipped = skipped if skipped is not None else []
    stopped, down, stray = None, False, []
    fresh, in_a_row = True, 0

    class Occupied(Exception):
        """A colleague or a delayed write has filled the cell between reads."""

    def check(item):
        """Read the sheet and say whether the item has landed; raises Stop when a card of this batch is out of place."""
        cells = read()
        found = strays(cells, items)
        if found:
            stray[:] = found
            raise Stop
        if look(cells, item):
            return True
        if any((c['row'], c['col']) == (item['row'], item['col']) and c.get('value') not in (None, '') for c in cells):
            raise Occupied
        return False

    def landed(item):
        for _ in range(UPLOAD_SECONDS // POLL_SECONDS):
            wait(POLL_SECONDS)
            if check(item):
                return True
        return False

    for item in ready:
        if stopped:
            failed.append((item, stopped))
            continue
        try:
            if not check(item):
                said = drop(item, fresh)
                if not landed(item):
                    # Before the second drop, wait and look once more: a slow first upload may still arrive.
                    wait(RETRY_WAIT)
                    if not check(item):
                        said = drop(item, True) or said
                        if not landed(item):
                            in_a_row += 1
                            fresh = True
                            failed.append((item, f'放了两次（中间等了 {RETRY_WAIT} 秒、重开了页面），每次 {UPLOAD_SECONDS} 秒内都没有出现在表里'
                                                 + (f'；ego 输出：{said}' if said else '')))
                            if in_a_row >= FAILED_IN_A_ROW:
                                stopped = f'连续 {in_a_row} 个视频重试后都没放上，多半是页面或登录出了问题，剩下的没有再试'
                            continue
            placed.append(entry(item))
            in_a_row, fresh = 0, False
        except Occupied:
            skipped.append(item)
        except Stop:
            where = '、'.join(f'{s["name"]} 在第 {s["row"]} 行第 {s["col"]} 列（应在第 {s["target_row"]} 行）' for s in stray)
            stopped = f'有视频落错了格子：{where}。按键选格在这张表上不可靠，剩下的没有放，免得放错行'
            failed.append((item, stopped))
        except Unavailable as error:
            stopped, down = str(error), True
            failed.append((item, stopped))
    if not down:
        try:
            # One last look: a slow upload counted as failed may have landed since, or landed somewhere else.
            cells = read()
            placed += [entry(item) for item, _ in failed if look(cells, item)]
            failed = [(item, reason) for item, reason in failed if not look(cells, item)]
            stray[:] = strays(cells, items)
        except Unavailable:
            pass
    return placed, [entry(item, reason) for item, reason in failed], stopped, stray


def ego_drop(ego, url, folder, round_file):
    space = 'Think Aloud ' + uuid.uuid4().hex[:12]
    started = False

    def run_round(source):
        # One file per invocation: reusing a module URL can replay the previous drop.
        path = round_file.with_name(round_file.stem + '-' + uuid.uuid4().hex[:12] + '.mjs')
        try:
            path.write_text(source, encoding='utf-8')
            run = subprocess.run([ego, 'nodejs', '-e', f"await import({json.dumps(path.as_uri())})"],
                                 capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Unavailable('ego lite 未能启动或响应，请确认表中是否已有附件') from error
        if run.returncode:
            said = f'{run.stdout}{run.stderr}'
            raise Unavailable(next((text for word, text in REASONS.items() if word in said),
                                   'ego lite 操作这张表时中途出错，请在 ego 里打开这张表看看'))

    def drop(item, fresh):
        nonlocal started
        run_round(script(url, item, folder / item['name'], fresh, space=space, create=not started))
        started = True

    def finish():
        if started:
            run_round(f'const task = await useTaskSpace({json.dumps(space)});\nawait task.finish({{keep:[]}});\n')

    drop.finish = finish
    return drop


def sheet_reader(doc):
    def read():
        try:
            return read_cells(doc)
        except (SystemExit, OSError, KeyError, IndexError, TypeError, ValueError) as error:
            # CLI errors can contain private document data. Do not copy them to the handover.
            raise Unavailable('未能读取草稿表，请先检查 POPO CLI 登录和表格权限') from error
    return read


def manual_preference():
    """Read just this copy's saved choice, whether running from its directory or with its Python."""
    for app in (Path(sys.executable).resolve().parent.parent, Path.cwd()):
        if (app / 'portable.json').is_file() and (app / 'agent_cli.py').is_file():
            try:
                config = json.loads((app / 'config.json').read_text(encoding='utf-8-sig'))
                return config.get('video_insertion', 'auto') == 'manual'
            except FileNotFoundError:
                continue
            except (OSError, ValueError, AttributeError):
                # Path 5: a locked or unreadable preference must not trigger an unwanted upload.
                return True
    return False


def address(row, col):
    letters = ''
    while col > 0:
        col, digit = divmod(col - 1, 26)
        letters = chr(65 + digit) + letters
    return f'{letters}{row}'


def checklist(report):
    """A movable handoff. No network calls, private table URLs, or absolute source paths."""
    path = Path(report['folder']).parent / '视频插入清单.txt'
    pending = report['failed']
    lines = ['Think Aloud  ·  私人草稿表', '',
             f'已放好 {len(report["placed"])} 个    已有其他内容 {len(report["skipped"])} 格    待处理 {len(pending)} 个']
    if report['stray']:
        lines += ['', '有附件落错格。请先核对下面的位置，再处理空格。']
        for item in report['stray']:
            lines.append(f'{item["name"]}   目前在 {address(item["row"],item["col"])}，应在第 {item["target_row"]} 行')
    if pending:
        lines += ['', '打开私人草稿表和旁边的 videos 文件夹。先选中下列单元格，再把对应视频拖进去。',
                  '每次确认文件名和位置。表里已经有内容的格子请跳过，上传中的先等它完成。', '']
        for item in pending:
            lines.append(f'{address(item["row"],item["col"])}    ←    {item["name"]}')
    if report['skipped']:
        lines += ['', '以下位置已有其他内容，已跳过。']
        lines += [f'{address(i["row"],i["col"])}    {i["name"]}' for i in report['skipped']]
    if report['stopped'] and pending:
        lines += ['', report['stopped']]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8-sig')
    return str(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('videos')
    parser.add_argument('--doc', required=True)
    parser.add_argument('--work', required=True)
    parser.add_argument('--manual', action='store_true', help='只生成本地编号视频与清单，不启动浏览器')
    args = parser.parse_args()
    jobs = json.loads(Path(args.videos).read_text(encoding='utf-8-sig'))
    if any(type(job.get(key)) is not int or job[key] < 0 for job in jobs for key in ('row', 'col')):
        parser.error('请按私人草稿表核对视频的行、列编号，从 0 起填整数。')
    jobs.sort(key=lambda job: (job['row'], job['col']))
    folder = Path(args.work).resolve() / 'videos'
    folder.mkdir(parents=True, exist_ok=True)
    read = sheet_reader(args.doc)
    try:
        cells, stopped = read(), None
    except Unavailable as error:
        # Still number and copy the videos, so the user can drag them in by hand.
        cells, stopped = [], str(error)
    ready, skipped, done = plan(jobs, cells)
    items = ready + skipped + done
    for item in items:
        target = folder / item['name']
        if Path(item['file']).resolve() != target.resolve():
            shutil.copyfile(item['file'], target)
    manual = args.manual or manual_preference()
    stray = strays(cells, items)
    if ready and not stopped:
        if stray:
            stopped = '发现视频位置不对，请核对后手动放入'
        elif manual:
            stopped = '已选择手动插入视频'
        elif not (ego := shutil.which('ego-browser')):
            stopped = '没有 ego 浏览器'
    if stopped or not ready:
        placed, failed = [], [entry(item, stopped) for item in ready]
    else:
        url = f'https://docs.popo.netease.com/lingxi/{args.doc}'
        drop = ego_drop(ego, url, folder, folder.parent / 'place-round.mjs')
        placed, failed, stopped, stray = place_all(ready, items, drop, read, skipped=skipped)
        if not stopped and not stray:
            try:
                drop.finish()
            except Unavailable:
                # Path 5: the browser may close after all verified writes. Keep the receipts.
                stopped = '已核对表格，浏览器标签页可能仍在打开'
    report = dict(folder=str(folder), placed=[entry(i) for i in done] + placed, skipped=[entry(i, '目标格已有内容') for i in skipped],
                  failed=failed, stopped=stopped, stray=stray)
    for group in ('placed', 'skipped', 'failed'):
        for item in report[group]:
            item['cell'] = address(item['row'], item['col'])
    report['checklist'] = checklist(report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
