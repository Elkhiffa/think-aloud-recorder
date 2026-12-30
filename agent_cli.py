"""Machine-readable local bridge. No model, watcher, upload or credential use."""
from session_metadata import acceptance, session_title
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

# Embedded portable Python can put its own app before the invoked script's
# directory. Keep this CLI and its protocol from the same checkout/install.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_protocol as protocol


def scan(database, publish=False, include_test=False):
    base = Path(database).resolve() / '场次'
    if not base.is_dir():
        raise ValueError('资料库中没有“场次”目录。请传入资料库根目录。')
    sessions, skipped = [], []
    ids = {}
    for file in sorted(base.glob('*/session.json')):
        folder = file.parent.resolve()
        if folder.parent != base.resolve():
            continue
        try:
            meta, _, _, complete = protocol._identity(folder)
            if meta.get('test') and not include_test:
                continue
            if meta['id'] in ids:
                ids[meta['id']] = None
            else:
                ids[meta['id']] = folder
        except (OSError, ValueError, TypeError) as error:
            skipped.append(dict(folder=str(folder), reason=str(error)))
    for ident, folder in ids.items():
        if folder is None:
            skipped.append(dict(session_id=ident, reason='场次编号重复，未选择任何副本。'))
            continue
        try:
            if publish:
                protocol.publish_ready(folder)
            meta, _, revision, marker = protocol._ready(folder)
            state = protocol.preprocessing_status(folder)
            sessions.append(dict(session_id=ident, folder=str(folder), revision=revision,
                                 title=session_title(meta),
                                 preprocessing=state, test=bool(meta.get('test')), **acceptance(meta)))
        except (OSError, ValueError, TypeError) as error:
            skipped.append(dict(session_id=ident, folder=str(folder), reason=str(error)))
    return dict(version=protocol.VERSION, sessions=sessions, skipped=skipped)


RECORDING_STATES = ('待开始', '启动中', '录制中', '保存中')


def transcription_status(folder):
    """Read-only: whether a session's transcript is ready, so an agent handed a session right after recording can
    wait for it. Waiting states are recording and pending; failed, not_started and no_narration will not finish
    on their own."""
    from review_runtime import transcription_status as derive
    meta = protocol._load(folder, 'session.json', 1024 * 1024)
    if meta.get('state') in RECORDING_STATES:
        state, error = 'recording', ''
    else:
        state, error = derive(folder, meta)
    try:
        protocol._ready(folder)
        published = True
    except (OSError, ValueError, TypeError):
        published = False
    from session_metadata import voice_notice
    result = dict(session_id=meta.get('id'), state=state, error=error, published=published,
                  preprocessing=protocol.preprocessing_status(folder).get('state'))
    notice = voice_notice(meta)
    if notice:
        result['voice_notice'] = notice
    return result


def frame(folder, at, output, width=1280):
    # Parallel agents stalled on 1920px PNGs (1-2 MB each); a 1280px JPEG (~150 KB) is the default, 1920 only on request.
    if not isinstance(width, int) or not 320 <= width <= 1920:
        raise ValueError('截图宽度需在 320–1920 之间。')
    meta, material, revision, _ = protocol._ready(folder)
    protocol._span(dict(start=at, end=at), material['duration'])
    output = Path(output).resolve()
    if output.is_relative_to(Path(folder).resolve()) or output.suffix.lower() not in ('.png', '.jpg'):
        raise ValueError('截图需保存到场次以外的工作目录，扩展名为 .png 或 .jpg。')
    if output.exists():
        raise ValueError('截图输出已存在，请使用新的文件名。')
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(output.stem + '.' + uuid.uuid4().hex + output.suffix)
    try:
        from recorder import FFMPEG, HIDDEN
        run = subprocess.run([str(FFMPEG), '-nostdin', '-hide_banner', '-loglevel', 'error',
                              '-ss', str(at), '-i', str(protocol._path(folder, '录像.mp4')),
                              '-frames:v', '1', '-vf', f'scale=min({width}\\,iw):-2',
                              *(['-q:v', '3'] if output.suffix.lower() == '.jpg' else []), '-y', str(tmp)],
                             capture_output=True, timeout=40, creationflags=HIDDEN)
        if run.returncode or not tmp.is_file():
            raise ValueError('无法在此时间提取画面，请检查录像。')
        if protocol._ready(folder)[2] != revision:
            raise ValueError('提取期间素材已更新，请重试。')
        # Windows rename fails if the destination appeared during extraction.
        os.rename(tmp, output)
        return dict(path=str(output), session_id=meta['id'], revision=revision, at=at,
                    source='录像.mp4', note='静态画面只证明此时画面，不证明前后过程。')
    finally:
        tmp.unlink(missing_ok=True)


def frames(folder, times, output, width=1280, extension='jpg'):
    """Decode nearby timestamps together. Publish only a complete, current set."""
    if not isinstance(width, int) or not 320 <= width <= 1920 or extension not in ('jpg', 'png'):
        raise ValueError('截图需为 JPG 或 PNG，宽度需在 320–1920 之间。')
    meta, material, revision, _ = protocol._ready(folder)
    for at in times:
        protocol._span(dict(start=at, end=at), material['duration'])
    output = Path(output).resolve()
    if output.is_relative_to(Path(folder).resolve()) or output.exists():
        raise ValueError('批量截图需使用场次以外的新目录。')
    output.parent.mkdir(parents=True, exist_ok=True)
    video = protocol._path(folder, '录像.mp4')
    from recorder import FFMPEG, HIDDEN
    # Path 2: separate distant seeks and bound simultaneous encoders. Keep
    # the original request numbers for repeated or out-of-order timestamps.
    groups = []
    for i, at in sorted(enumerate(times), key=lambda item: item[1]):
        if not groups or len(groups[-1]) == 12 or at - groups[-1][0][1] > 6:
            groups.append([])
        groups[-1].append((i, at))
    names = [f'{i+1:04d}.{extension}' for i in range(len(times))]
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        for group in groups:
            base = group[0][1]
            cmd = [str(FFMPEG), '-nostdin', '-hide_banner', '-loglevel', 'error',
                   '-filter_threads', '2', '-ss', str(base), '-i', str(video)]
            for i, at in group:
                # Seek by presentation time, not by assuming a fixed frame rate.
                cmd.extend(['-ss', f'{at-base:.6f}', '-map', '0:v:0', '-frames:v', '1',
                            '-vf', f'scale=min({width}\\,iw):-2',
                            *(['-q:v', '3'] if extension == 'jpg' else []), names[i]])
            run = subprocess.run(cmd, cwd=temp, capture_output=True, timeout=40, creationflags=HIDDEN)
            images = [Path(temp) / names[i] for i, _ in group]
            if run.returncode or any(not image.is_file() or not image.stat().st_size for image in images):
                raise ValueError('有时间点无法提取画面，请检查录像和时间。')
        if protocol._ready(folder)[2] != revision:
            raise ValueError('提取期间素材已更新，请重试。')
        os.rename(temp, output)
    return [dict(path=str(output/name), session_id=meta['id'], revision=revision, at=at,
                 source='录像.mp4', note='静态画面只证明此时画面，不证明前后过程。')
            for name, at in zip(names, times)]


def main(argv=None):
    parser = argparse.ArgumentParser(description='Think Aloud 外部预处理接口（本地文件，JSON 输出）')
    commands = parser.add_subparsers(dest='command', required=True)
    for action in ('status', 'preview', 'apply'):
        command = commands.add_parser('vocabulary-' + action, help='本机预设词库快照：回读、预览或应用；需要运行中的记录器')
        command.add_argument('--app-root', default=str(Path(__file__).resolve().parent))
        if action == 'apply':
            command.add_argument('--plan', required=True, help='vocabulary-preview 保存的计划 JSON')
        else:
            command.add_argument('--preset', required=action == 'preview', help='稳定预设 ID')
            command.add_argument('--source', action='append', default=[], help='词库目录中的 TXT 文件名；可重复指定')
            if action == 'preview':
                command.add_argument('--output', required=True, help='在工作目录保存计划；不覆盖已有文件')
    discovery = commands.add_parser('scan', help='扫描已就绪场次；--publish 为旧场次补发信号')
    discovery.add_argument('database')
    discovery.add_argument('--publish', action='store_true')
    discovery.add_argument('--include-test', action='store_true')
    context_build = commands.add_parser('context-build', help='本地 OCR 生成情景轨道；--output 将派生数据写到工作目录')
    context_build.add_argument('session')
    context_build.add_argument('--interval', type=float, default=5, help='单层模式抽帧间隔（目录无 title_regions 时）')
    context_build.add_argument('--title-interval', type=float, default=2, help='两层模式标题区识别间隔')
    context_build.add_argument('--full-interval', type=float, default=10, help='两层模式整屏识别间隔')
    context_build.add_argument('--start', type=float, default=0)
    context_build.add_argument('--end', type=float)
    context_build.add_argument('--output')
    context_build.add_argument('--rematch', action='store_true', help='按当前界面目录重算分段，不重新 OCR')
    context_read = commands.add_parser('context-read', help='读取指定区间的情景文字；--compact 合并相邻重复标题')
    context_read.add_argument('session')
    context_read.add_argument('--start', type=float)
    context_read.add_argument('--end', type=float)
    context_read.add_argument('--compact', action='store_true')
    context_read.add_argument('--output', help='读取 context-build --output 保存的情景轨道')
    layout_apply = commands.add_parser('layout-apply', help='把随软件带的游戏版式规则写进资料库的界面目录（启用界面路径识别）；旧目录保留备份')
    layout_apply.add_argument('vault', help='单个游戏的资料库文件夹')
    layout_apply.add_argument('--game', help='游戏名，默认取资料库文件夹名')
    layout_apply.add_argument('--dry-run', action='store_true', help='只检查，不写入')
    context_rebuild = commands.add_parser('context-rebuild', help='按版式规则重建资料库各场的情景轨道；可中断后重跑，已重建的跳过；1 小时录像约 20–60 分钟')
    context_rebuild.add_argument('vault', help='单个游戏的资料库文件夹')
    context_rebuild.add_argument('--game', help='游戏名，默认取资料库文件夹名')
    context_rebuild.add_argument('--workers', type=int, default=2, help='同时重建的场次数')
    commands.add_parser('ocr-status', help='本地文字识别是否可用；缺识别组件时请用户在 设置 → 通用 里下载，不要自行下载')
    catalog_validate = commands.add_parser('catalog-validate', help='检查单游戏界面目录格式及重复编号')
    catalog_validate.add_argument('vault')
    catalog_validate.add_argument('game')
    catalog_suggest = commands.add_parser('catalog-suggest', help='只读统计标题区高频文字及出现时间，供人工命名')
    catalog_suggest.add_argument('session')
    catalog_suggest.add_argument('--top', type=int, default=30)
    catalog_hotwords = commands.add_parser('catalog-hotwords', help='导出界面和元素名称、别名为去重 TXT 词表')
    catalog_hotwords.add_argument('vault')
    catalog_hotwords.add_argument('game')
    catalog_hotwords.add_argument('--output', required=True)
    catalog_confirm = commands.add_parser('catalog-confirm', help='把用户确认的提议界面收为新界面或并入已有界面；不改写场次结果')
    catalog_confirm.add_argument('vault')
    catalog_confirm.add_argument('game')
    catalog_confirm.add_argument('--proposed', required=True)
    confirm_target = catalog_confirm.add_mutually_exclusive_group(required=True)
    confirm_target.add_argument('--new', dest='new_id')
    confirm_target.add_argument('--into')
    catalog_confirm.add_argument('--name')
    catalog_rename = commands.add_parser('catalog-rename', help='把目录里的界面改为新编号或并入另一界面，旧编号保留为别名；不改写场次结果')
    catalog_rename.add_argument('vault')
    catalog_rename.add_argument('game')
    catalog_rename.add_argument('old')
    rename_target = catalog_rename.add_mutually_exclusive_group(required=True)
    rename_target.add_argument('--new', dest='new_id')
    rename_target.add_argument('--into')
    catalog_rename.add_argument('--name')
    for action in ('list', 'add', 'update', 'move', 'merge', 'dismiss', 'link', 'unlink'):
        issue_command = commands.add_parser('issues-' + action, help='管理资料库级议题标签；合并保留结果及校准历史')
        issue_command.add_argument('vault')
        if action == 'add':
            issue_command.add_argument('--title', required=True)
            issue_command.add_argument('--id')
            issue_command.add_argument('--status', choices=('candidate', 'confirmed'), default='candidate')
            issue_command.add_argument('--parent', help='建为该洞察或议题的下级')
        elif action == 'move':
            issue_command.add_argument('id')
            move_target = issue_command.add_mutually_exclusive_group(required=True)
            move_target.add_argument('--parent', help='挪到这个洞察或议题下')
            move_target.add_argument('--top', action='store_true', help='挪回顶层，成为洞察')
        elif action == 'update':
            issue_command.add_argument('id', nargs='?')
            issue_command.add_argument('--file', help='批量修改 JSON（UTF-8）：[{id,title?,description?,status?}]；长说明用它，不经命令行参数')
            issue_command.add_argument('--title')
            issue_command.add_argument('--description')
            issue_command.add_argument('--status', choices=('candidate', 'confirmed'))
        elif action == 'dismiss':
            issue_command.add_argument('id')
        elif action == 'merge':
            issue_command.add_argument('from_id')
            issue_command.add_argument('into_id')
        elif action == 'link':
            issue_command.add_argument('--file', help='批量对应 JSON：[{issue,session_id,instance_id,reason,role}]')
            issue_command.add_argument('--issue')
            issue_command.add_argument('--session')
            issue_command.add_argument('--instance')
            issue_command.add_argument('--reason', default='')
            issue_command.add_argument('--role', choices=('support', 'counter'), default='support')
        elif action == 'unlink':
            issue_command.add_argument('issue', nargs='?')
            issue_command.add_argument('--file', help='批量撤下 JSON：[{issue,session_id,instance_id}]')
            issue_command.add_argument('--session')
            issue_command.add_argument('--instance')
    fix_propose = commands.add_parser('transcript-fix-propose', help='提议转写修正（全库规则或单处），交用户确认；不改逐字稿')
    fix_propose.add_argument('vault')
    fix_propose.add_argument('--file', required=True, help='JSON（UTF-8）：[{from,to,basis,session_id?,ref?}]；不写 session_id/ref 即全库规则')
    fix_propose.add_argument('--worker', required=True)
    fix_list = commands.add_parser('transcript-fix-list', help='列出转写修正和它在逐字稿里的全部命中，供用户确认前逐条看')
    fix_list.add_argument('vault')
    fix_list.add_argument('--status', choices=('proposed', 'confirmed', 'rejected', 'all'), default='proposed')
    fix_list.add_argument('--session')
    for verb in ('confirm', 'reject'):
        fix_decide = commands.add_parser('transcript-fix-' + verb, help='用户在对话里看过命中后' + ('确认' if verb == 'confirm' else '驳回') + '转写修正')
        fix_decide.add_argument('vault')
        fix_decide.add_argument('ids', nargs='+')
    fix_exclude = commands.add_parser('transcript-fix-exclude', help='让全库规则跳过某一段（那里的转写本来就对）')
    fix_exclude.add_argument('vault')
    fix_exclude.add_argument('id')
    fix_exclude.add_argument('--session', required=True)
    fix_exclude.add_argument('--ref', required=True)
    tags_report = commands.add_parser('tags-report', help='列出系统/玩法标签的条数、没有标签的证据和没打标签的活动')
    tags_report.add_argument('vault')
    tags_write = commands.add_parser('tags-write', help='校验后整份写入 tags.json；用户设的封面保留')
    tags_write.add_argument('vault')
    tags_write.add_argument('--file', required=True)
    feedback_list = commands.add_parser('feedback-list', help='读出用户在洞察窗口留下的反馈')
    feedback_list.add_argument('vault')
    feedback_list.add_argument('--open', action='store_true', help='只列未处理的')
    feedback_resolve = commands.add_parser('feedback-resolve', help='按反馈调整后标记已处理，写明改了什么')
    feedback_resolve.add_argument('vault')
    feedback_resolve.add_argument('id')
    feedback_resolve.add_argument('--note', required=True)
    instances_query = commands.add_parser('instances-query', help='按议题、界面或判断类型跨场次筛选已完成结果')
    instances_query.add_argument('vault')
    instances_query.add_argument('--issue', action='append')
    instances_query.add_argument('--screen')
    instances_query.add_argument('--element')
    instances_query.add_argument('--kind', choices=sorted(set(protocol.DESIGN_DEFECTS) | set(protocol.LEGACY_KINDS)))
    instances_query.add_argument('--session')
    instances_query.add_argument('--bug', choices=('explicit', 'suspected', 'any'), help='只看单场标了 bug 的实例：明说、疑似或两者')
    export = commands.add_parser('export-rows', help='把场次的判断整理成可直接填表的行（导出到团队表格用）；只读，含版本验收场次')
    export.add_argument('vault')
    export.add_argument('--session', action='append', help='场次编号，可重复')
    export.add_argument('--all', action='store_true', help='全部已整理的场次')
    insight_validate = commands.add_parser('insight-validate', help='核对资料库洞察报告里的实例和议题引用')
    insight_validate.add_argument('vault')
    insight_validate.add_argument('report', help='洞察/ 目录下的报告文件名')
    bug_hits = commands.add_parser('bug-hits', help='列出记录者原话中提到 bug 的位置及是否已整理')
    bug_hits.add_argument('vault')
    visual = commands.add_parser('visual-nodes', help='本地逐帧检测画面变化；不调用模型，不写入场次')
    visual.add_argument('session')
    visual.add_argument('--output', required=True, help='资料库之外的新输出目录')
    visual.add_argument('--start', type=float, default=0)
    visual.add_argument('--end', type=float)
    visual.add_argument('--max-images', type=int, default=120)
    visual.add_argument('--image-mode', choices=('sequential','seek'), default='sequential',
                        help='配图解码方式；seek 严格复现已选帧，检测仍逐帧进行')
    visual_read = commands.add_parser('visual-read', help='分页读取候选索引和图片路径')
    visual_read.add_argument('index')
    visual_read.add_argument('--start', type=float)
    visual_read.add_argument('--end', type=float)
    visual_read.add_argument('--offset', type=int, default=0)
    visual_read.add_argument('--limit', type=int, default=40)
    visual_overview = commands.add_parser('visual-overview', help='完整时间范围的紧凑导航；不展开原话、图片或低层节点')
    visual_overview.add_argument('index')
    visual_overview.add_argument('--bins', type=int, default=32)
    candidates = commands.add_parser('visual-candidates', help='紧凑读取短区间内的主要与弱候选；不展开原话或整段运动树')
    candidates.add_argument('index')
    candidates.add_argument('--start',type=float,required=True)
    candidates.add_argument('--end',type=float,required=True)
    candidates.add_argument('--offset',type=int,default=0)
    candidates.add_argument('--limit',type=int,default=24)
    candidates.add_argument('--level',choices=('all','primary','weak'),default='all')
    candidates.add_argument('--parent',help='仅在 --level weak 时按主要候选 ID 展开')
    candidates.add_argument('--image-stats',action='store_true',help='按需读取最多12张已有JPEG的像素统计，不解码视频')
    visual_plan = commands.add_parser('visual-plan', help='复用已有索引，分组并建立首轮、补图和复核共用的预算')
    visual_plan.add_argument('index')
    visual_plan.add_argument('--output', required=True)
    visual_plan.add_argument('--total-views', type=int, default=24)
    visual_plan.add_argument('--initial-views', type=int, default=12)
    visual_plan.add_argument('--review-views', type=int, default=4)
    visual_packet = commands.add_parser('visual-packet', help='带问题领取一小包画面；不调用模型')
    visual_packet.add_argument('plan')
    visual_packet.add_argument('--request-id', required=True)
    visual_packet.add_argument('--phase', required=True, choices=('initial','inspect','review'))
    visual_packet.add_argument('--question', required=True)
    visual_packet.add_argument('--at', action='append', type=float)
    visual_packet.add_argument('--start', type=float)
    visual_packet.add_argument('--end', type=float)
    visual_packet.add_argument('--limit', type=int, default=6)
    visual_packet.add_argument('--image-width',type=int,choices=(960,1920),default=960,
                               help='图片最大宽度；1920仅用于需辨认小字的定向补图，不放大原片')
    compare = commands.add_parser('visual-compare', help='短窗内比较局部像素状态，仅输出候选 PTS，不发放图片')
    compare.add_argument('plan')
    compare.add_argument('--request-id', required=True)
    compare.add_argument('--question', required=True)
    compare.add_argument('--start', type=float, required=True)
    compare.add_argument('--end', type=float, required=True)
    compare.add_argument('--region', type=float, nargs=4, metavar=('X','Y','WIDTH','HEIGHT'),
                         help='归一化局部区域，默认全画面；先按原片裁切再比较')
    compare.add_argument('--mode', choices=('candidates','scan'), default='candidates',
                         help='candidates 比较已有候选（最多120秒），scan 明确逐帧细扫（最多30秒）')
    compare.add_argument('--limit', type=int, default=8, help='最多返回1–24个有序像素发生段，截断明确披露')
    visual_budget = commands.add_parser('visual-budget', help='查看本场取材计划的共用预算')
    visual_budget.add_argument('plan')
    extend = commands.add_parser('visual-budget-extend',help='按关键证据需要显式追加额度，保留累计用量')
    extend.add_argument('plan')
    extend.add_argument('--request-id',required=True)
    extend.add_argument('--additional',type=int,required=True)
    extend.add_argument('--reason',required=True)
    visual_review = commands.add_parser('visual-review', help='仅在本机打开候选检查页；Ctrl+C 结束')
    visual_review.add_argument('index')
    visual_review.add_argument('--port', type=int, default=0)
    naming = commands.add_parser('name-activities', help='按已完成事件概括内容，为未命名场次命名或保留手动标题，分别保存短标题与内容详情')
    naming.add_argument('session')
    naming.add_argument('--file', help='工作目录中的活动命名候选 JSON；省略则读取当前命名上下文')
    naming.add_argument('--apply', action='store_true', help='原子保存具体内容标签与名称，保留手动前缀并更新自动摘要；默认仅预览')
    inputs_summary = commands.add_parser('inputs-summary', help='把同一按键或摇杆的连续操作合并成可读区段；首尾编号可作证据引用')
    inputs_summary.add_argument('session')
    inputs_summary.add_argument('--start', type=float)
    inputs_summary.add_argument('--end', type=float)
    inputs_summary.add_argument('--range', dest='ranges', type=float, nargs=2, action='append',
                                metavar=('START', 'END'), help='按顺序汇总多段，可重复，本批合计最多 600 秒')
    inputs_summary.add_argument('--stream', action='store_true',
                                help='复用本场索引，每行输入一批区间如 [[2,5],[10,12]]，每行返回一批，输入结束即退出')
    clip = commands.add_parser('clip', help='截一段录像，画面下方带操作记录，存成 MP4，用于依赖操作才看得懂的问题；只读场次')
    clip.add_argument('session')
    clip.add_argument('--start', type=float, required=True)
    clip.add_argument('--end', type=float, required=True, help='片段 2–20 秒：只截这次操作和它的结果')
    clip.add_argument('--output', required=True, help='.mp4，存到场次以外的工作目录')
    clip.add_argument('--width', type=int, default=1920, help='宽度 480–1920，默认 1920（和录像一样）')
    clip.add_argument('--sheet', help='同时存一张逐帧拼图（.jpg），用来核对视频拍到了什么')
    clips_build = commands.add_parser('clips-build', help='按已提交结果补齐场次的证据视频（文件丢失或上次生成失败时用）')
    clips_build.add_argument('session')
    game_windows = commands.add_parser('game-windows', help='整屏录制的场次：列出到过前台的窗口和各自时长；--set 改哪些算游戏（操作记录里“游戏在前台”随之重判，原始记录不动）')
    game_windows.add_argument('session')
    game_windows.add_argument('--set', nargs=2, action='append', metavar=('EXE', 'WINDOW_CLASS'), help='算作游戏的窗口，照列表里的 exe 和 window_class 填；可重复，给出的就是全部')
    transcription = commands.add_parser('transcription-status', help='只读：这一场转写到哪了（recording / pending 继续等；ready 可整理；failed / not_started / no_narration 不会自己完成）')
    transcription.add_argument('session')
    batch = commands.add_parser('frames', help='批量提取画面，按请求顺序存到新目录')
    batch.add_argument('session')
    batch.add_argument('--at', action='append', type=float, required=True, help='录像秒数，可重复')
    batch.add_argument('--output', required=True, help='场次以外尚不存在的目录')
    batch.add_argument('--width', type=int, default=1280)
    batch.add_argument('--format', choices=('jpg','png'), default='jpg')
    for name in ('publish', 'status', 'evidence', 'quote-words', 'claim', 'reprocess', 'renew', 'fail', 'validate', 'submit', 'frame'):
        command = commands.add_parser(name)
        command.add_argument('session')
        if name in ('renew', 'fail', 'submit'):
            command.add_argument('--token', required=True)
        if name in ('claim', 'reprocess', 'renew'):
            command.add_argument('--seconds', type=int, default=1800)
        if name in ('claim', 'reprocess'):
            command.add_argument('--worker', required=True)
        if name in ('fail', 'reprocess'):
            command.add_argument('--reason', required=True)
        if name in ('validate', 'submit'):
            command.add_argument('--file', required=True, help='工作目录中的候选结果 JSON')
        if name == 'evidence':
            command.add_argument('--start', type=float)
            command.add_argument('--end', type=float)
        if name == 'quote-words':
            command.add_argument('--ref', required=True, help='指定一条原话引用，如 t000040；保留原始词序号')
            command.add_argument('--offset', type=int, default=0)
            command.add_argument('--limit', type=int, default=80, help='每页词数，1–200；默认 80')
        if name == 'frame':
            command.add_argument('--at', type=float, required=True)
            command.add_argument('--output', required=True, help='.jpg（推荐）或 .png，存到场次以外的工作目录')
            command.add_argument('--width', type=int, default=1280, help='最大宽度，默认 1280；看小字时用 1920')
    args = parser.parse_args(argv)
    try:
        name = args.command
        if name.startswith('vocabulary-'):
            from vocabulary_ipc import request, MAX_MESSAGE
            action = name.removeprefix('vocabulary-')
            if action == 'apply':
                plan = Path(args.plan)
                if plan.stat().st_size > MAX_MESSAGE:
                    raise ValueError('计划超过 2 MB。')
                payload = dict(action=action, plan=json.loads(plan.read_text(encoding='utf-8-sig')))
            else:
                payload = dict(action=action, preset_id=args.preset, sources=args.source)
            result = request(args.app_root, payload)
            if result.get('ok') and action == 'preview':
                with Path(args.output).open('x', encoding='utf-8') as output:
                    json.dump(result['data'], output, ensure_ascii=False, indent=2, allow_nan=False)
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0 if result.get('ok') else 1
        elif name == 'scan':
            value = scan(args.database, args.publish, args.include_test)
        elif name == 'context-build':
            from context_track import build
            value = build(args.session, interval=args.interval, title_interval=args.title_interval,
                          full_interval=args.full_interval, start=args.start,
                          end=args.end, output=args.output, rematch=args.rematch)
        elif name == 'layout-apply':
            from game_catalog import apply_layout
            value = apply_layout(args.vault, args.game, args.dry_run)
        elif name == 'context-rebuild':
            from context_track import rebuild
            value = rebuild(args.vault, args.game, args.workers,
                            progress=lambda line: print(line, file=sys.stderr, flush=True))
        elif name == 'ocr-status':
            import importlib.util
            from ocr_component import MISSING, OcrComponent, ensure_importable
            builtin = importlib.util.find_spec('rapidocr_onnxruntime') is not None
            component = OcrComponent(Path(__file__).resolve().parent).status()
            ready = ensure_importable()
            value = dict(ready=ready, source='runtime' if builtin else 'component',
                         component=dict(state=component['state'], id=component['revision'], path=component['path']),
                         message=None if ready else MISSING)
        elif name == 'context-read':
            from context_track import read_track
            value = read_track(args.session, start=args.start, end=args.end,
                               compact=args.compact, output=args.output)
        elif name == 'catalog-validate':
            from game_catalog import validate
            value = validate(args.vault, args.game)
        elif name == 'catalog-suggest':
            from game_catalog import suggest
            value = suggest(args.session, args.top)
        elif name == 'catalog-hotwords':
            from game_catalog import hotwords
            value = hotwords(args.vault, args.game, args.output)
        elif name == 'catalog-confirm':
            from game_catalog import confirm_proposed
            value = confirm_proposed(args.vault, args.game, args.proposed, args.new_id, args.name, args.into)
        elif name == 'catalog-rename':
            from game_catalog import rename_screen
            value = rename_screen(args.vault, args.game, args.old, args.new_id, args.name, args.into)
        elif name.startswith('issues-'):
            import issue_registry as issues
            if name == 'issues-list':
                value = issues.list_issues(args.vault)
            elif name == 'issues-add':
                value = issues.add_issue(args.vault, args.title, args.id, args.status, args.parent)
            elif name == 'issues-update':
                if bool(args.file) == bool(args.id):
                    raise ValueError('issues-update 需要议题编号或 --file，二选一。')
                if args.file:
                    value = issues.update_issues(args.vault, json.loads(Path(args.file).read_text(encoding='utf-8-sig')))
                else:
                    value = issues.update_issue(args.vault, args.id, args.title, args.description, args.status)
            elif name == 'issues-move':
                value = issues.move_issue(args.vault, args.id, None if args.top else args.parent)
            elif name == 'issues-merge':
                value = issues.merge_issues(args.vault, args.from_id, args.into_id)
            elif name == 'issues-dismiss':
                value = issues.dismiss_issue(args.vault, args.id)
            elif name == 'issues-link':
                if args.file:
                    rows = json.loads(Path(args.file).read_text(encoding='utf-8-sig'))
                else:
                    rows = [dict(issue=args.issue, session_id=args.session, instance_id=args.instance,
                                 reason=args.reason, role=args.role)]
                value = issues.link_instances(args.vault, rows)
            elif args.file:
                value = issues.unlink_instances(args.vault, json.loads(Path(args.file).read_text(encoding='utf-8-sig')))
            elif args.issue and args.session and args.instance:
                value = issues.unlink_instance(args.vault, args.issue, args.session, args.instance)
            else:
                raise ValueError('issues-unlink 需要 议题编号 --session --instance，或 --file。')
        elif name.startswith('transcript-fix-'):
            import transcript_corrections as fixes
            if name == 'transcript-fix-propose':
                value = fixes.propose(args.vault, json.loads(Path(args.file).read_text(encoding='utf-8-sig')), args.worker)
            elif name == 'transcript-fix-list':
                value = fixes.list_corrections(args.vault, args.status, args.session)
            elif name == 'transcript-fix-exclude':
                value = fixes.exclude(args.vault, args.id, args.session, args.ref)
            else:
                value = fixes.decide(args.vault, args.ids, 'confirmed' if name == 'transcript-fix-confirm' else 'rejected')
        elif name == 'tags-report':
            from evidence_tags import report
            value = report(args.vault)
        elif name == 'tags-write':
            from evidence_tags import write_tags
            value = write_tags(args.vault, json.loads(Path(args.file).read_text(encoding='utf-8-sig')))
        elif name == 'feedback-list':
            from user_feedback import list_feedback
            value = list_feedback(args.vault, args.open)
        elif name == 'feedback-resolve':
            from user_feedback import resolve_feedback
            value = resolve_feedback(args.vault, args.id, args.note)
        elif name == 'instances-query':
            from issue_registry import query_instances
            value = query_instances(args.vault, args.issue, args.screen, args.element, args.kind, args.session, args.bug)
        elif name == 'export-rows':
            from export_rows import export_rows
            value = export_rows(args.vault, args.session, args.all)
        elif name == 'insight-validate':
            from insight_report import validate_report
            value = validate_report(args.vault, args.report)
        elif name == 'bug-hits':
            from insight_report import bug_hits
            value = bug_hits(args.vault)
        elif name == 'visual-nodes':
            from visual_nodes import extract
            def progress(value):
                print(json.dumps(dict(progress=value), ensure_ascii=False), file=sys.stderr, flush=True)
            value = extract(args.session, args.output, start=args.start, end=args.end,
                            max_images=args.max_images, progress=progress, image_mode=args.image_mode)
        elif name == 'visual-read':
            from visual_nodes import read_index
            value = read_index(args.index, start=args.start, end=args.end, offset=args.offset, limit=args.limit)
        elif name == 'visual-overview':
            from visual_nodes import read_overview
            value = read_overview(args.index, bins=args.bins)
        elif name == 'visual-plan':
            from visual_evidence import create_plan
            value = create_plan(args.index, args.output, total=args.total_views,
                                initial=args.initial_views, review=args.review_views)
        elif name == 'visual-candidates':
            from visual_nodes import read_candidates
            value = read_candidates(args.index,start=args.start,end=args.end,offset=args.offset,limit=args.limit,
                                    level=args.level,parent=args.parent,image_stats=args.image_stats)
        elif name == 'visual-packet':
            from visual_evidence import packet
            value = packet(args.plan, args.request_id, phase=args.phase, question=args.question,
                           times=args.at, start=args.start, end=args.end, limit=args.limit,
                           image_width=args.image_width)
        elif name == 'visual-budget':
            from visual_evidence import budget_status
            value = budget_status(args.plan)
        elif name == 'visual-compare':
            from visual_compare import compare
            value = compare(args.plan, args.request_id, question=args.question,
                            start=args.start, end=args.end, region=args.region,
                            mode=args.mode, limit=args.limit)
        elif name == 'visual-budget-extend':
            from visual_evidence import extend_budget
            value = extend_budget(args.plan,args.request_id,additional=args.additional,reason=args.reason)
        elif name == 'visual-review':
            from visual_nodes import review_server
            with review_server(args.index, args.port) as server:
                print(json.dumps(dict(ok=True, url=server.review_url)), flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
            return 0
        elif name == 'publish':
            value = protocol.publish_ready(args.session)
        elif name == 'status':
            value = protocol.agent_status(args.session)
        elif name == 'transcription-status':
            value = transcription_status(args.session)
        elif name == 'game-windows':
            from input_capture import front_candidates
            from session_metadata import set_game_windows
            folder = Path(args.session)
            read_meta = lambda: json.loads((folder / 'session.json').read_text(encoding='utf-8'))
            if args.set:
                if read_meta().get('state') == '录制中':
                    raise ValueError('这一场还在录制，结束后再改游戏窗口。')
                set_game_windows(folder, [list(item) for item in args.set])
            meta = read_meta()
            value = dict(session_id=meta.get('id'), chosen=isinstance(meta.get('game_windows'), list),
                         windows=front_candidates(folder, meta, float((meta.get('media') or {}).get('duration') or 0)))
        elif name == 'evidence':
            value = protocol.evidence(args.session, args.start, args.end)
        elif name == 'quote-words':
            value = protocol.quote_words(args.session, args.ref, args.offset, args.limit)
        elif name == 'claim':
            value = protocol.claim(args.session, args.worker, args.seconds)
        elif name == 'reprocess':
            value = protocol.reprocess(args.session, args.worker, args.reason, args.seconds)
        elif name == 'renew':
            value = protocol.renew(args.session, args.token, args.seconds)
        elif name == 'fail':
            value = protocol.fail(args.session, args.token, args.reason)
        elif name == 'frame':
            value = frame(args.session, args.at, args.output, args.width)
        elif name == 'frames':
            value = frames(args.session, args.at, args.output, args.width, args.format)
        elif name == 'clip':
            from clip_export import make_clip
            value = make_clip(args.session, args.start, args.end, args.output, args.width, args.sheet)
        elif name == 'clips-build':
            from clip_export import build_clips
            value = build_clips(args.session)
        elif name == 'inputs-summary':
            if args.stream or args.ranges:
                if args.start is not None or args.end is not None or (args.stream and args.ranges):
                    inputs_summary.error('--start/--end、--range、--stream 三种用法不能混用。')
                index = protocol.InputSummaryIndex(args.session)
                if args.stream:
                    for line in sys.stdin:
                        batch = index.query(json.loads(line))
                        print(json.dumps(dict(ok=True, data=batch), ensure_ascii=False, allow_nan=False), flush=True)
                    return 0
                value = index.query(args.ranges)
            else:
                if args.start is None or args.end is None:
                    inputs_summary.error('单段查询请同时提供 --start 和 --end。')
                value = protocol.input_summary(args.session, args.start, args.end)
        elif name == 'name-activities':
            candidate = None
            if args.file:
                path = Path(args.file)
                if path.stat().st_size > 65536:
                    raise ValueError('活动命名候选超过64 KB。')
                candidate = json.loads(path.read_text(encoding='utf-8-sig'))
            value = protocol.name_activities(args.session, candidate, apply=args.apply)
        else:
            path = Path(args.file)
            if path.stat().st_size > protocol.MAX_RESULT:
                raise ValueError('候选结果超过 2 MB。')
            candidate = json.loads(path.read_text(encoding='utf-8-sig'))
            if name == 'submit':
                value = protocol.submit(args.session, args.token, candidate)
            else:
                value = protocol.validate_result(args.session, candidate)
                from event_edits import reviewed
                correction_review = reviewed(args.session, candidate)
                if correction_review:
                    value['corrections_review'] = correction_review
                if value.get('instances'):
                    # Path 3: the same writing warnings the submit receipt carries, seen before submitting.
                    value['statement_check'] = protocol.statement_check(value['instances'])
        print(json.dumps(dict(ok=True, data=value), ensure_ascii=False, allow_nan=False))
        return 0
    except Exception as error:
        print(json.dumps(dict(ok=False, error=str(error)), ensure_ascii=False))
        return 1


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
