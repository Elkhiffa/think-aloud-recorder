"""把操作记录视频作为附件放进已写好的 POPO 表格：表格只显示文件名，点开全屏播放。

POPO 的表格接口写不出附件卡片（照原样写回也只显示文字），网页上把文件拖进单元格才行。所以这里用 ego 浏览器：
键盘选中目标格，再模拟把文件拖进去，不弹系统文件窗口。文件落在当前选中的格子，所以每放一个都回读整张表：
本批任何一张卡片落在它自己目标格以外的格子，说明按键选格在这张表上不可靠，立即停下，不继续往下放，免得整批错行。
一个视频到时没落下，等一会儿重开页面再放一次；仍没落下就记为没放上，接着放下一个。环境不可用（没有 ego、ego 起不来、
表格读不了、连续两个视频重试后都没落下）时不再逐个试，剩下的全部列为没放上并写明原因。
视频都已按编号存好，没放上的由用户手动拖进去。

用法："$PY" -B -X utf8 place_videos.py <videos.json> --doc <docId> --work <工作目录>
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from read_table import popo  # noqa: E402

PREFIX = '操作记录录屏'
UPLOAD_SECONDS = 90
POLL_SECONDS = 3
# Before the second try: lets a slow upload from the first try finish and show up, so it isn't dropped twice.
RETRY_WAIT = 10
# Two videos in a row that still don't land after their retry: the page or the login is the problem, not the files.
FAILED_IN_A_ROW = 2
# An empty spot in the sheet to take keyboard focus; a click only selects, and Ctrl+Home follows at once.
FOCUS = (1600, 700)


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


def script(url, job, path, first):
    """One round in ego: select the cell by keyboard, then drop the file on the sheet."""
    arrows = f"for (let i = 0; i < {job['row']}; i++) await page.keyboard.press('ArrowDown');\nfor (let i = 0; i < {job['col']}; i++) await page.keyboard.press('ArrowRight');"
    opening = f"await page.goto({json.dumps(url)});\nawait page.waitForTimeout(6000);\n" if first else ''
    return f"""const task = await taskSpace("think aloud export");
const page = task.page("p1");
{opening}await page.mouse.click({FOCUS[0]}, {FOCUS[1]}, {{ label: "focus the sheet" }});
await page.keyboard.press("Control+Home");
await page.waitForTimeout(200);
{arrows}
await page.waitForTimeout(300);
const data = {{ items: [], files: [{json.dumps(str(path))}], dragOperationsMask: 1 }};
for (const type of ["dragEnter", "dragOver", "drop"]) {{
  await page.cdp("Input.dispatchDragEvent", {{ type, x: {FOCUS[0]}, y: {FOCUS[1]}, data }});
  await page.waitForTimeout(200);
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


def place_all(ready, items, drop, read, wait=time.sleep):
    """Place each ready video; one that won't land is retried once and then left for the user, and the run goes on.

    drop(item, fresh) runs one ego round (fresh reopens the page) and returns the tail of ego's output; read() returns
    the sheet's cells. Either raises Unavailable when the environment is down. items is every numbered video in the
    batch, for the stray check. Returns (placed, failed, stopped, stray)."""
    placed, failed = [], []  # failed holds (item, reason) until the end
    stopped, down, stray = None, False, []
    fresh, in_a_row = True, 0

    def check(item):
        """Read the sheet and say whether the item has landed; raises Stop when a card of this batch is out of place."""
        cells = read()
        found = strays(cells, items)
        if found:
            stray[:] = found
            raise Stop
        return look(cells, item)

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
    def drop(item, fresh):
        round_file.write_text(script(url, item, folder / item['name'], fresh), encoding='utf-8')
        try:
            run = subprocess.run([ego, 'nodejs', '-e', f"await import({json.dumps(round_file.as_uri())})"], capture_output=True, text=True, encoding='utf-8', errors='replace')
        except OSError as error:
            raise Unavailable(f'ego 浏览器启动不了：{error}') from error
        return (run.stderr or run.stdout or '')[-160:].strip()
    return drop


def sheet_reader(doc):
    def read():
        try:
            return read_cells(doc)
        except SystemExit as error:
            raise Unavailable(f'表格读不了：{error}') from error
    return read


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('videos')
    parser.add_argument('--doc', required=True)
    parser.add_argument('--work', required=True)
    args = parser.parse_args()
    jobs = json.loads(Path(args.videos).read_text(encoding='utf-8'))
    folder = Path(args.work).resolve() / 'videos'
    folder.mkdir(parents=True, exist_ok=True)
    read = sheet_reader(args.doc)
    try:
        cells, stopped = read(), None
    except Unavailable as error:
        # Still number and copy the videos, so the user can drag them in by hand.
        cells, stopped = [], str(error)
    ready, skipped, done = plan(jobs, cells)
    for item in ready + skipped + done:
        shutil.copyfile(item['file'], folder / item['name'])
    ego = shutil.which('ego-browser')
    if not ego and not stopped:
        stopped = '没有 ego 浏览器'
    if stopped:
        placed, failed, stray = [], [entry(item, stopped) for item in ready], []
    else:
        url = f'https://docs.popo.netease.com/lingxi/{args.doc}'
        drop = ego_drop(ego, url, folder, Path(args.work).resolve() / 'place-round.mjs')
        placed, failed, stopped, stray = place_all(ready, ready + skipped + done, drop, read)
    report = dict(folder=str(folder), placed=[entry(i) for i in done] + placed, skipped=[entry(i, '目标格已有内容') for i in skipped],
                  failed=failed, stopped=stopped, stray=stray)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
