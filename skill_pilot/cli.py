from .platform_support import rmtree
import argparse
import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .scan import scan
from .store import apply, backups, preview, restore, target_home
from .environment import tool_environment
from . import operations, projects, skill_health

SUGGESTION_STATES = {'pending': '待审核', 'accepted': '已接受', 'rejected': '已拒绝', 'withdrawn': '已撤回'}


def remind_labels():
    """装完技能后提醒正在操作的 Agent 顺手整理中文名；任何 AI 都能照做，用户不用另外开口。"""
    from . import labels
    try:
        count = len(labels.pending(target_home())['skills'])
    except (OSError, ValueError, KeyError, TypeError):
        return
    if count:
        print(f'下一步：有 {count} 个技能还没有中文名和说明。请接着运行 `skill-pilot labels --json`，'
              '按其中的规则整理后用 `skill-pilot labels --save <文件> --json` 写回；这只改看板里的显示，不用再问用户。',
              file=sys.stderr)


def _health_options(command):
    command.add_argument('--days', type=int, default=7, help='统计最近几天（1–90，默认 7）')
    command.add_argument('--sort', choices=skill_health.SORTS, default='attention', help='排行排序方式')
    command.add_argument('--json', action='store_true', help='输出完整机器可读结果')


def main():
    parser = argparse.ArgumentParser(description="Skill Pilot：本机技能管理")
    commands = parser.add_subparsers(dest="command", required=True)
    inventory = commands.add_parser("scan", help="盘点本机 Agent 和技能")
    inventory.add_argument("--json", action="store_true", help="输出完整机器可读结果")
    commands.add_parser("ui", help="打开中文看板").add_argument('--json', action='store_true')
    commands.add_parser('doctor', help='只读查看脱敏环境与最近错误').add_argument('--json', action='store_true')
    hub = commands.add_parser('hub', aliases=['team-hub'], help='运行团队分享站或管理成员')
    hub_commands = hub.add_subparsers(dest='hub_command', required=True)
    serving = hub_commands.add_parser('serve', help='启动分享站')
    serving.add_argument('--host', default='0.0.0.0', help='监听地址，默认局域网所有地址')
    serving.add_argument('--port', type=int, default=8765, help='监听端口，默认 8765')
    serving.add_argument('--open', action='store_true', help='开放加入：知道地址的同事填名字就能加入，不用口令')
    serving.add_argument('--feedback-webhook', help='飞书多维表格自动化接收地址；也可设置 SKILL_PILOT_HUB_FEEDBACK_WEBHOOK')
    serving.add_argument('--github-refresh-hours', help='GitHub 最近热门刷新间隔（小时，1–720，默认 168 即每周一次）；也可设置 SKILL_PILOT_HUB_GITHUB_REFRESH_HOURS')
    member = hub_commands.add_parser('add-member', help='添加成员并显示一次口令')
    member.add_argument('name', help='成员显示名')
    members = hub_commands.add_parser('members', help='查看成员名单，不显示口令')
    removing = hub_commands.add_parser('remove-member', help='删除成员和他的分享')
    removing.add_argument('member_id', help='成员编号')
    activity = hub_commands.add_parser('activity', help='查看成员每日打开看板与近期活跃统计')
    activity.add_argument('--days', type=int, default=30, help='统计最近几天（1–90，默认 30）')
    activity.add_argument('--json', action='store_true', help='输出完整机器可读结果')
    hub_health = hub_commands.add_parser('health', help='查看团队技能健康排行')
    _health_options(hub_health)
    for command in (serving, member, members, removing, activity, hub_health):
        command.add_argument('--data', required=True, help='分享站数据文件夹（必须指定）')
    migrate = commands.add_parser("migrate", help="预览整理或在模拟目录确认执行")
    mode = migrate.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="只读生成整理预览")
    mode.add_argument("--apply", action="store_true", help="确认执行已核对的预览")
    migrate.add_argument("--plan-id")
    migrate.add_argument("--agents", nargs="+", help="要接入的 Agent，默认内置档案中的 Agent")
    migrate.add_argument("--choices", help="核对结果文件：choices 与 sources 两个对象")
    migrate.add_argument("--json", action="store_true")
    saved = commands.add_parser("backups", help="查看整理前备份")
    saved.add_argument("--json", action="store_true")
    cleanup_command = commands.add_parser('cleanup', help='手动挑选技能撤下，或查看已撤下的技能')
    cleanup_command.add_argument('skills', nargs='*', metavar='SKILL')
    cleanup_command.add_argument('--list', action='store_true')
    cleanup_command.add_argument('--yes', action='store_true')
    cleanup_command.add_argument('--json', action='store_true')
    withdrawn_command = commands.add_parser('restore-withdrawn', help='恢复已撤下技能的原分配')
    withdrawn_command.add_argument('skills', nargs='+')
    withdrawn_command.add_argument('--json', action='store_true')
    source_command = commands.add_parser('set-source', help='补登记来源并重新校准原始版本')
    source_command.add_argument('skill')
    source_command.add_argument('--repo')
    source_command.add_argument('--path')
    source_command.add_argument('--self-made', action='store_true', help='不再跟上游，改成自制，之后用 update-local 更新')
    source_command.add_argument('--branch', help='跟着这个分支检查更新，默认跟仓库的默认分支')
    source_command.add_argument('--yes', action='store_true')
    source_command.add_argument('--json', action='store_true')
    exporting = commands.add_parser('export-config', help='导出可分享的技能清单和分配')
    exporting.add_argument('--output', default='skill-pilot-config.json', help='保存位置，不覆盖已有文件')
    exporting.add_argument('--agent', help='只导出这个 Agent 在用的技能，默认全部在用技能')
    exporting.add_argument('--json', action='store_true')
    importing = commands.add_parser('import-config', help='预览或批量导入分享的技能配置')
    importing.add_argument('file')
    importing.add_argument('--agent', action='append', help='改为分配给本机的这些 Agent')
    importing.add_argument('--yes', action='store_true')
    importing.add_argument('--json', action='store_true')
    undo = commands.add_parser("restore", help="确认还原到指定备份")
    undo.add_argument("backup_id")
    undo.add_argument("--json", action="store_true")
    local_update = commands.add_parser('update-local', help='用本地文件夹更新一个自制技能')
    local_update.add_argument('skill')
    local_update.add_argument('folder')
    local_update.add_argument('--yes', action='store_true')
    local_update.add_argument('--json', action='store_true')
    adding = commands.add_parser('add-agent', help='按文件夹接入一个 Agent')
    adding.add_argument('--name', required=True, help='显示名字')
    adding.add_argument('folder', help='这个 Agent 的技能文件夹')
    adding.add_argument('--yes', action='store_true')
    adding.add_argument('--json', action='store_true')
    watching = commands.add_parser('watch-updates', help='设置某个技能检查更新时怎么提醒')
    watching.add_argument('skill')
    watching.add_argument('--mode', choices=['all', 'description', 'off'], required=True)
    watching.add_argument('--yes', action='store_true')
    watching.add_argument('--json', action='store_true')
    labeling = commands.add_parser('labels', help='列出还没有中文名和说明的技能，或写回整理结果')
    labeling.add_argument('--save', metavar='FILE', help='写回整理好的 JSON 文件（- 表示从标准输入读）')
    labeling.add_argument('--json', action='store_true')
    extras = commands.add_parser('extra-sources', help='查看或记下主目录里另外放着技能的文件夹')
    extras.add_argument('folder', nargs='?')
    extras.add_argument('--remove', action='store_true', help='不再额外查看这个文件夹')
    extras.add_argument('--json', action='store_true')
    sharing_team = commands.add_parser('team', help='团队商店：查看、上架、下架、按名称安装')
    team_commands = sharing_team.add_subparsers(dest='team_command', required=True)
    team_list = team_commands.add_parser('list', help='查看团队商店里的技能')
    team_health = team_commands.add_parser('health', help='查看团队技能健康排行')
    _health_options(team_health)
    team_health.add_argument('--no-sync', action='store_true', help='只查看排行，跳过本机上报')
    team_publish = team_commands.add_parser('publish', help='把本机在用的技能上架到分享站')
    team_publish.add_argument('skills', nargs='+', metavar='SKILL')
    team_publish.add_argument('--note', action='append', default=[], metavar='技能=推荐语', help='给同事看的推荐语')
    team_publish.add_argument('--replaces', action='append', default=[], metavar='技能=旧技能1,旧技能2',
                              help='声明该技能替代的旧技能名称，多个用逗号分隔')
    team_publish.add_argument('--clear-replaces', action='append', default=[], metavar='技能',
                              help='清除该技能已声明的替代旧技能')
    team_publish.add_argument('--replacement-note', action='append', default=[], metavar='技能=替代说明',
                              help='替代旧技能时的简短说明')
    team_publish.add_argument('--no-require', action='append', default=[], metavar='技能=依赖',
                              help='预览认错的依赖，不算作这个技能需要的')
    team_publish.add_argument('--skip-pack', action='append', default=[], metavar='编号', help='不要预览里的这个技能包')
    team_publish.add_argument('--pack', metavar='包名', help='把这次列出的技能组成一个技能包；包名已有时加进那个包')
    team_unpublish = team_commands.add_parser('unpublish', help='从分享站下架自己上架的技能')
    team_unpublish.add_argument('skills', nargs='+', metavar='SKILL')
    team_unpublish.add_argument('--replaced-by', metavar='新技能', help='推荐同事改用的另一个已上架技能名称')
    team_unpublish.add_argument('--replacement-note', metavar='说明', help='下架时附带的替代说明')
    team_install = team_commands.add_parser('install', help='按名称从团队商店安装')
    team_install.add_argument('name', help='技能名称或中文名')
    team_install.add_argument('--author', help='有重名时指定上架人')
    team_install.add_argument('--agent', action='append', default=[], help='装好后分配给这个 Agent，可以重复指定')
    team_install.add_argument('--replace-action', action='append', default=[], metavar='动作或旧技能=动作',
                              help='本机已有被替代旧版时的处理方式：keep（保留，默认）、withdraw（撤下）或 delete（删除）')
    suggest = team_commands.add_parser('suggest', help='预览本机改动，提交给原作者审核')
    suggest.add_argument('name', help='技能名称或中文名')
    suggest.add_argument('--author', help='有重名时指定上架人')
    suggest.add_argument('--message', default='', help='给原作者的改进说明')
    suggestions = team_commands.add_parser('suggestions', help='查看收到和发出的改进建议')
    suggestions.add_argument('--role', choices=('incoming', 'outgoing', 'all'), default='all',
                             help='只看收到的、发出的，或两者都看')
    suggestions.add_argument('--all', action='store_true', help='包括已处理的建议')
    suggestions.add_argument('--skill', default='', help='只看这个技能')
    review = team_commands.add_parser('review', help='查看文件改动，采纳、融合发布、退回或撤回建议')
    review.add_argument('id', help='建议编号')
    action = review.add_mutually_exclusive_group()
    action.add_argument('--accept', action='store_true', help='接受建议并上架新版')
    action.add_argument('--reject', action='store_true', help='拒绝建议')
    action.add_argument('--withdraw', action='store_true', help='撤回自己发出、还没审核的建议')
    action.add_argument('--export', action='store_true', help='把当前版和建议原包导出到临时目录')
    action.add_argument('--merged', metavar='目录', help='用融合后的完整技能目录发布新版')
    review.add_argument('--note', default='', help='给提交人的审核说明')
    review.add_argument('--release-note', help='给全组看的变化，最多 80 字，不填自动概括')
    review.add_argument('--allow-stale', action='store_true', help='确认用建议中的文件替换已更新的线上版本')
    review.add_argument('--expected-version', default='', help='融合或覆盖时核对过的当前线上版本编号')
    team_deliverable = team_commands.add_parser('deliverable', help='把一份成品（网页文件夹）上架到分享站，只限团队成员查看')
    team_deliverable.add_argument('folder', help='成品文件夹，首页是 index.html')
    team_deliverable.add_argument('--id', required=True, help='成品编号：字母、数字、点、横线或下划线')
    team_deliverable.add_argument('--title', required=True, help='成品名字')
    team_deliverable.add_argument('--version', default='', help='版本，例如 v1.6')
    team_deliverable.add_argument('--summary', default='', help='一句话说明')
    team_deliverable.add_argument('--skill', action='append', default=[], help='用到的技能，按使用顺序，可重复')
    team_deliverable.add_argument('--recipe', help='复刻配方文件（Markdown）')
    team_verify = team_commands.add_parser('verify', help='逐个核对本机文件与分享站的技能或成品')
    team_verify.add_argument('name', help='技能名称或成品编号')
    team_verify.add_argument('--folder', required=True, help='要比较的本机文件夹')
    team_verify.add_argument('--type', choices=('skill', 'deliverable'), help='选技能（skill）或成品（deliverable）')
    team_verify.add_argument('--author', help='有重名时指定上架人')
    for command in (team_publish, team_deliverable):
        command.add_argument('--allow-omissions', default='', metavar='核对编号',
                             help='接受省略预览列出的文件，填入预览显示的核对编号')
    team_deliverable_remove = team_commands.add_parser('deliverable-remove', help='从分享站下架自己上架的成品')
    team_deliverable_remove.add_argument('id', help='成品编号')
    team_doc = team_commands.add_parser('doc', help='上传或更新一篇团队分享文档（Markdown 及可选配图/附件）')
    team_doc.add_argument('source', help='Markdown 文档文件，或包含正文与配图的文件夹')
    team_doc.add_argument('--id', default='', help='文档编号（留空自动生成；更新旧文档时填原编号）')
    team_doc.add_argument('--title', default='', help='文档标题（留空从一级标题或文件名提取）')
    team_doc.add_argument('--category', default=None, help='分类或期数标签，例如 Workshop 纪要、工具指南')
    team_doc.add_argument('--summary', default=None, help='简短摘要（选填）')
    team_doc.add_argument('--asset', action='append', default=[], help='额外附带的配图或附件文件，可重复')
    team_doc.add_argument('--clear-assets', action='store_true', help='更新文档时清空原有附件（默认单文件更新会保留已有附件）')
    team_doc_list = team_commands.add_parser('doc-list', help='查看团队分享站里的分享文档')
    team_doc_remove = team_commands.add_parser('doc-remove', help='删除自己上传的分享文档')
    team_doc_remove.add_argument('id', help='文档编号')
    team_doc_show = team_commands.add_parser('doc-show', help='阅读一篇分享文档的正文和附件清单')
    team_doc_show.add_argument('id', help='文档编号或标题')
    team_doc_show.add_argument('--author', help='有重名时指定发布人')
    team_deliverable_list = team_commands.add_parser('deliverable-list', help='查看团队分享站里的成品')
    discussion_types = ('skill', 'deliverable', 'doc')
    team_comments = team_commands.add_parser(
        'comments', help='查看讨论区留言；不写对象时列出哪些技能、成品和分享文档下有留言')
    team_comments.add_argument('type', nargs='?', choices=discussion_types,
                               help='skill（技能）、deliverable（成品）或 doc（分享文档）')
    team_comments.add_argument('target', nargs='?', help='技能名称或中文名、成品编号、文档编号或标题')
    team_comments.add_argument('--author', help='有重名时指定上架人或发布人')
    team_comment = team_commands.add_parser('comment', help='在技能、成品或分享文档下留言或回复')
    team_comment.add_argument('type', choices=discussion_types,
                              help='skill（技能）、deliverable（成品）或 doc（分享文档）')
    team_comment.add_argument('target', help='技能名称或中文名、成品编号、文档编号或标题')
    team_comment.add_argument('body', help='留言内容')
    team_comment.add_argument('--reply-to', default='', metavar='留言编号', help='回复这条留言')
    team_comment.add_argument('--author', help='有重名时指定上架人或发布人')
    team_comment_delete = team_commands.add_parser('comment-delete', help='删除自己的留言，或自己上架内容下的留言')
    team_comment_delete.add_argument('id', help='留言编号')
    for command in (team_publish, team_unpublish, team_install, team_deliverable, team_deliverable_remove,
                    suggest, review, team_doc, team_doc_remove, team_comment, team_comment_delete):
        command.add_argument('--yes', action='store_true')
    for command in (team_list, team_publish, team_unpublish, team_install, team_deliverable, team_deliverable_remove,
                    suggest, suggestions, review, team_doc, team_doc_list, team_doc_remove,
                    team_doc_show, team_deliverable_list, team_verify, team_comments, team_comment, team_comment_delete):
        command.add_argument('--json', action='store_true')
    checking = commands.add_parser('check-updates', help='只读检查技能更新')
    checking.add_argument('--json', action='store_true')
    updating = commands.add_parser('update', help='核对并更新选中的技能')
    updating.add_argument('skills', nargs='+')
    updating.add_argument('--yes', action='store_true')
    updating.add_argument('--choice', choices=['keep', 'upstream', 'merge'])
    updating.add_argument('--review', help='已生成的合并预览编号')
    updating.add_argument('--merge-id', action='append', default=[], help='已核对合并的 技能=编号')
    updating.add_argument('--confirm-lark-cli', action='store_true', help='单独确认同时升级飞书工具')
    updating.add_argument('--json', action='store_true')
    project_commands = commands.add_parser('project', help='管理项目文件夹').add_subparsers(dest='project_command', required=True)
    for action in ('list', 'add', 'remove'):
        command = project_commands.add_parser(action)
        command.add_argument('--json', action='store_true')
        if action != 'list':
            command.add_argument('location', help='项目文件夹的位置' if action == 'add' else '项目编号或名称')
            command.add_argument('--yes', action='store_true')
        if action == 'add':
            command.add_argument('--name', help='项目显示名称')
    for name in ('status', 'list', 'assign', 'unassign', 'absorb', 'install', 'log', 'undo'):
        command = commands.add_parser(name)
        command.add_argument('--json', action='store_true')
        if name in {'list', 'assign', 'unassign'}:
            command.add_argument('--agent')
        if name in {'list', 'assign', 'unassign', 'install'}:
            command.add_argument('--project', help='已登记的项目编号或名称')
        if name in {'assign', 'unassign'}:
            command.add_argument('skill')
            command.add_argument('--yes', action='store_true')
        if name == 'assign':
            command.add_argument('--withdraw-global', action='store_true', help='启用到项目时同时撤下全局分配')
            command.add_argument('--confirm-external', action='store_true', help='确认解除 Codex 中此技能的停用设置并启用')
        if name == 'absorb':
            command.add_argument('--all', action='store_true')
            command.add_argument('--yes', action='store_true')
            command.add_argument('--path', action='append', help='只统一管理此副本（相对于用户目录，可重复）')
            command.add_argument('--choose', action='append', default=[], help='技能=store 或 技能=副本相对路径，可重复')
            command.add_argument('--revision', help='副本预览返回的核对编号')
        if name == 'install':
            command.add_argument('source', metavar='SOURCE', help='GitHub 链接，或本机的技能文件夹')
            command.add_argument('--skill', action='append')
            command.add_argument('--agent', action='append', default=[])
            command.add_argument('--yes', action='store_true')
        if name == 'undo':
            command.add_argument('id')
    release = commands.add_parser('release', help='停止管理，保留外部入口并清理库内副本')
    release.add_argument('skill')
    release.add_argument('--yes', action='store_true')
    release.add_argument('--json', action='store_true')
    args = parser.parse_args()
    if args.command in {'list', 'assign', 'unassign'} and not (args.agent or args.project):
        parser.error('请指定 --agent 或 --project。')
    if args.command == 'assign' and args.withdraw_global and not args.project:
        parser.error('同时撤下全局分配时，请指定 --project。')
    installing = args.command in {'install', 'absorb', 'import-config'} or getattr(args, 'team_command', '') == 'install'
    if installing and getattr(args, 'yes', False):
        atexit.register(remind_labels)
    if args.command == 'doctor':
        from .diagnostics import bundle
        result = bundle()
        print(result['text'] if args.json else '本机诊断（已脱敏）\n' + result['text'])
        return
    if args.command in {'hub', 'team-hub'}:
        from . import team_hub
        try:
            team_hub.run(args)
        except ValueError as error:
            print(str(error))
            raise SystemExit(1)
        except (OSError, OverflowError):
            print('分享站没能启动或读写数据，请检查数据文件夹权限、监听地址和端口。')
            raise SystemExit(1)
        return
    os.environ['PATH'] = tool_environment(target_home())['PATH']
    if args.command == 'cleanup':
        if args.list and (args.skills or args.yes):
            parser.error('--list 只查看已撤下的技能，不能同时指定技能或 --yes。')
        if not args.list and not args.skills:
            parser.error('请指定要撤下的技能，或用 --list 查看已撤下的技能。')
    def fail(error, **details):
        print(json.dumps({'error': str(error), **details}, ensure_ascii=False) if args.json else str(error))
        raise SystemExit(1)

    def attempt(work):
        try:
            result = work()
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else result['message'])
        except (ValueError, OSError, KeyError, TypeError) as error:
            fail(error)
    if args.command == 'labels':
        from . import labels
        home = target_home()
        def work():
            if not args.save:
                found = labels.pending(home)
                names = '、'.join(s['name'] for s in found['skills'][:10])
                return {**found, 'message': f"有 {len(found['skills'])} 个技能待整理" + (f"：{names}…" if names else '。')}
            raw = sys.stdin.read() if args.save == '-' else Path(args.save).read_text()
            try:
                value = json.loads(raw)
            except ValueError:
                raise ValueError('整理结果不是有效的 JSON。') from None
            return labels.save_answers(home, value)
        attempt(work)
        return
    if args.command == 'extra-sources':
        from .extra_sources import add, ensure, paths, remove
        home = target_home()
        try:
            ensure(home)
            if args.remove and not args.folder:
                raise ValueError('请填写要不再查看的文件夹。')
            if args.folder:
                message = remove(home, args.folder) if args.remove else add(home, args.folder)
            else:
                listed = paths(home)
                message = '还没有额外的技能源。' if not listed else '额外查看这些文件夹：\n' + '\n'.join(listed)
            result = {'message': message, 'paths': paths(home)}
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else result['message'])
        except (ValueError, OSError) as error:
            fail(error)
        return
    if args.command in {'export-config', 'import-config'}:
        from . import sharing
        try:
            if args.command == 'export-config':
                config = sharing.export_config(agent=args.agent)
                path = Path(args.output).expanduser().absolute()
                try:
                    with path.open('x', encoding='utf-8') as stream:
                        stream.write(json.dumps(config, ensure_ascii=False, indent=2) + '\n')
                except FileExistsError:
                    raise ValueError('保存位置已有文件，请换一个文件名。') from None
                result = {'path': str(path), 'count': len(config['skills']),
                          'message': f'已导出 {len(config["skills"])} 个技能的配置；把文件交给对方的 Agent 即可。'}
            else:
                config = sharing.read_config(args.file)
                result = (sharing.import_config(config, args.agent) if args.yes else
                          sharing.preview_import(config, args.agent))
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(result['message'])
                if 'path' in result:
                    print(result['path'])
                for item in result.get('skipped', []):
                    print(item['name'] + '：' + item['reason'])
                if result.get('unmapped_agents'):
                    print('本机还没接入：' + '、'.join(result['unmapped_agents']) + '；可用 --agent 指定接收方。')
                if args.command == 'import-config' and not args.yes:
                    print('确认安装和分配时，在同一命令后加 --yes；已有技能内容会保留。')
                if result.get('id'):
                    print('可以撤销：skill-pilot undo ' + result['id'])
            if args.command == 'import-config' and args.yes and not result['complete']:
                raise SystemExit(2)
        except (ValueError, OSError, KeyError, TypeError) as error:
            fail(error)
        return
    if args.command in {'cleanup','restore-withdrawn','set-source'}:
        from . import cleanup
        try:
            if args.command == 'cleanup':
                result = (cleanup.list_withdrawn() if args.list else
                          cleanup.apply(args.skills, confirmed=True) if args.yes else cleanup.preview(args.skills))
            elif args.command == 'restore-withdrawn':
                result = cleanup.restore(args.skills)
            elif args.self_made:
                if args.repo or args.path or args.branch:
                    raise ValueError('改成自制时不用填 --repo、--path 或 --branch。')
                result = operations.mark_self_made(args.skill, args.yes)
            else:
                if not (args.repo and args.path):
                    raise ValueError('请填写 --repo 和 --path；不再跟上游的话，改用 --self-made。')
                result = operations.set_source(args.skill,args.repo,args.path,args.yes,branch=args.branch)
            if args.json:
                print(json.dumps(result,ensure_ascii=False,indent=2))
            elif args.command == 'cleanup' and args.list:
                print('已撤下：'+'、'.join(r['name'] for r in result['withdrawn']) if result['withdrawn'] else '还没有已撤下的技能。')
            else:
                print(result['message'])
                for line in result.get('dependency_warnings', []):
                    print(line)
                for warning in result.get('path_warnings',[]):
                    print('受影响的文件：'+warning['file'])
                if args.command == 'cleanup' and not args.yes:
                    print('请核对上述影响，加 --yes 执行。')
            return
        except (ValueError,OSError,KeyError,TypeError) as error:
            fail(error)
    if args.command == 'update-local':
        attempt(lambda: operations.update_local(args.skill, args.folder, confirmed=args.yes))
        return
    if args.command == 'add-agent':
        from . import agents as agent_management
        def work():
            request = [{'name': args.name, 'skill_root': args.folder}]
            plan = agent_management.preview_join(request)
            if args.yes:
                return agent_management.join(request, plan['plan_id'])
            count = len(plan['skills'])
            names = '、'.join(p['name'] for p in plan['profiles'])
            return {'message': f'将接入「{names}」，会登记 {count} 个技能。请核对后加 --yes 执行。',
                    'agents': plan['agents'], 'skills': [skill['name'] for skill in plan['skills']]}
        attempt(work)
        return
    if args.command == 'watch-updates':
        from . import updates
        def work():
            if not args.yes:
                raise ValueError('请先确认，再加 --yes 保存这个提醒方式。')
            return updates.set_watch(args.skill, args.mode, confirmed=True)
        attempt(work)
        return
    if args.command == 'team':
        from . import team
        home = target_home()
        def pairs(values, label):
            result = [value.partition('=') for value in values]
            if any(not name or not text for name, _, text in result):
                parser.error(label + ' 请写成 技能=内容。')
            return [(name, text) for name, _, text in result]
        def named(title, name):
            return f'{title}（{name}）' if title and title != name else name
        def local_time(stamp):
            from datetime import datetime
            try:
                return datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone().strftime('%Y-%m-%d %H:%M')
            except ValueError:
                return stamp[:16]
        try:
            if args.team_command == 'health':
                result = team.skill_health(home, args.days, args.sort, sync=not args.no_sync)
                skill_health.print_ranking(result, args.json)
                return
            if args.team_command == 'list':
                result = team.catalog(home)
            elif args.team_command == 'suggest':
                saved, result = team.suggestion_preview(home, args.name, args.message, author=args.author)
                if args.yes:
                    result = {**team.suggestion_submit(home, saved, args.message),
                              **{k: result[k] for k in ('summary', 'files', 'blocked')}}
            elif args.team_command == 'suggestions':
                result = team.suggestions_list(home, args.role, 'all' if args.all else 'pending', args.skill)
            elif args.team_command == 'review' and args.merged is not None:
                try:
                    result = team.suggestion_merge(home, args.id, args.merged, args.expected_version, review_note=args.note,
                                                   release_note=args.release_note or '', confirmed=args.yes)
                except team.RequestError as error:
                    if error.status == 409:
                        fail(error, status=409, expected_current_version=args.expected_version,
                             **{k: error.body[k] for k in ('stale', 'current_version') if k in error.body})
                    raise
            elif args.team_command == 'review':
                if args.release_note is not None:
                    if not args.accept:
                        raise ValueError('--release-note 只用于 --accept 或 --merged。')
                    team.team_hub.release_note_text(args.release_note)
                result = (team.suggestion_export(home, args.id) if args.export else
                          team.suggestion_detail(home, args.id))
                if args.accept or args.reject or args.withdraw:
                    if not args.yes:
                        result.update(needs_confirmation=True,
                                      action='accept' if args.accept else 'reject' if args.reject else 'withdraw')
                        if args.release_note:
                            result['release_note'] = args.release_note.strip()
                    elif args.withdraw:
                        result = {**team.suggestion_withdraw(home, args.id), 'message': '已撤回这条改进建议。'}
                    elif args.accept:
                        if result.get('stale'):
                            if not args.allow_stale or not args.expected_version:
                                raise ValueError(
                                    '原作者已发布新版，请先预览确认改动，再带上 --allow-stale --expected-version ' +
                                    result['current_version'] + ' --yes 执行。')
                            expected = args.expected_version
                        else:
                            expected = args.expected_version or result['current_version']
                        result = team.suggestion_accept(home, args.id, args.note, args.allow_stale, expected,
                                                        release_note=args.release_note or '')
                    else:
                        result = team.suggestion_reject(home, args.id, args.note)
            elif args.team_command == 'publish':
                replaces = {}
                for skill_name, text in pairs(args.replaces, '--replaces'):
                    replaces[skill_name] = replaces[skill_name] + ',' + text if skill_name in replaces else text
                result = team.publish(home, args.skills, dict(pairs(args.note, '--note')),
                                      [list(p) for p in pairs(args.no_require, '--no-require')],
                                      args.skip_pack, args.yes, args.pack,
                                      replaces=replaces,
                                      clear_replaces=args.clear_replaces,
                                      replacement_notes=dict(pairs(args.replacement_note, '--replacement-note')),
                                      allow_omissions=args.allow_omissions)
            elif args.team_command == 'unpublish':
                result = team.unpublish(home, args.skills, args.yes,
                                        replaced_by=args.replaced_by,
                                        replacement_note=args.replacement_note)
            elif args.team_command == 'deliverable':
                recipe = Path(args.recipe).expanduser().read_text(encoding='utf-8') if args.recipe else ''
                result = team.publish_deliverable(home, args.folder, args.id, args.title, args.version,
                                                  args.summary, args.skill, recipe, args.yes,
                                                  allow_omissions=args.allow_omissions)
            elif args.team_command == 'verify':
                result = team.verify(home, args.name, args.folder, args.type, args.author)
            elif args.team_command == 'deliverable-remove':
                result = team.remove_deliverable(home, args.id, args.yes)
            elif args.team_command == 'doc':
                source_path = Path(args.source).expanduser().absolute()
                preserve = bool(args.id and source_path.is_file() and not args.asset and not args.clear_assets)
                merge = bool(args.id and source_path.is_file() and args.asset and not args.clear_assets)
                result = team.publish_doc(home, source=args.source, identity=args.id, title=args.title,
                                          category=args.category, summary=args.summary, assets=args.asset,
                                          confirmed=args.yes, preserve_files=preserve, merge_files=merge)
            elif args.team_command == 'doc-list':
                result = team.list_docs(home)
            elif args.team_command == 'doc-remove':
                result = team.remove_doc(home, args.id, args.yes)
            elif args.team_command == 'doc-show':
                target = team.discussion_target(home, 'doc', args.id, args.author)
                result = team.doc_detail(home, target['member']['id'], target['id'])
            elif args.team_command == 'deliverable-list':
                result = team.list_deliverables(home)
            elif args.team_command == 'comments':
                if args.type is None:
                    result = team.discussion_overview(home)
                elif not args.target:
                    parser.error('请写上要看的技能名称、成品编号或文档编号。')
                else:
                    target = team.discussion_target(home, args.type, args.target, args.author)
                    result = {**team.discussions_list(home, args.type, target['target_key']),
                              'title': target['title']}
            elif args.team_command == 'comment':
                body = team.team_hub.clean_discussion_body(args.body)
                target = team.discussion_target(home, args.type, args.target, args.author)
                thread = team.discussions_list(home, args.type, target['target_key'])
                if not thread['discussions_supported']:
                    raise ValueError(team.DISCUSSIONS_UNSUPPORTED)
                reply = next((c for c in thread['comments'] if c['id'] == args.reply_to), None)
                if args.reply_to and reply is None:
                    raise ValueError(f'这条讨论里没有编号为 {args.reply_to} 的留言，可以先运行 '
                                     f'skill-pilot team comments 查看。')
                if args.yes:
                    result = {**team.discussion_post(home, args.type, target['target_key'], body, args.reply_to),
                              'title': target['title']}
                else:
                    where = f'{team.DISCUSSION_LABELS[args.type]}「{target["title"]}」'
                    result = {'needs_confirmation': True, 'target_type': args.type,
                              'target_key': target['target_key'], 'title': target['title'],
                              'reply_to_id': args.reply_to, 'body': body,
                              'message': (f'将在{where}下回复 {reply["author"]["name"]} 的留言' if reply else
                                          f'将在{where}下发表留言') + '，团队成员都能看到。'}
            elif args.team_command == 'comment-delete':
                result = team.discussion_delete(home, args.id, confirmed=args.yes)
            else:
                result = team.install_named(home, args.name, args.author, args.agent, args.yes,
                                            replace_actions=args.replace_action)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            elif args.team_command == 'suggestions':
                if not result['supported']:
                    print(team.SUGGESTIONS_UNSUPPORTED)
                elif not result['suggestions']:
                    print('没有符合条件的改进建议。')
                for row in result['suggestions']:
                    print(f'{row["id"]}  {row["skill_name"]}（{SUGGESTION_STATES[row["status"]]}）'
                          f'  {row["author_name"]} → {row["target_member_name"]}  {row["message"]}')
            elif args.team_command in {'suggest', 'review'}:
                if 'diff' in result:
                    print(f'{result["author_name"]} 对「{result["skill_name"]}」的建议（原作者：{result["target_member_name"]}）')
                    print(f'{SUGGESTION_STATES[result["status"]]}  提交时间 {result["created_at"]}')
                    print(f'提交时的线上版本 {result["base_version"][:12]}，建议版本 {result["version"][:12]}')
                    if result['current_revision'] is not None:
                        print(f'目前已上架第 {result["current_revision"]} 版（{result["current_version"][:12]}）')
                    if result['reviewed_at']:
                        print('审核时间 ' + result['reviewed_at'])
                    if result['published_version']:
                        print('已发布的版本 ' + result['published_version'][:12])
                print(result['message'])
                if result.get('export'):
                    print('当前线上版本 ' + result['current_version'])
                    print('当前文件目录 ' + result['export']['current'])
                    print('建议文件目录 ' + result['export']['proposed'])
                if result.get('review_note'):
                    print('审核说明：' + result['review_note'])
                if result.get('release_note'):
                    print('给全组看的变化：' + result['release_note'])
                if result.get('stale'):
                    print('线上版本已经更新。请核对下列改动，确定要覆盖新版时加 --allow-stale --expected-version ' +
                          result.get('current_version', '') + '。')
                changes = result.get('diff', result)
                if 'summary' in changes:
                    summary = changes['summary']
                    print(f'新增 {len(summary["added"])} 个，修改 {len(summary["modified"])} 个，'
                          f'删除 {len(summary["removed"])} 个，保留 {summary["unchanged_count"]} 个。')
                for file in changes.get('files', []):
                    label = {'added': '新增', 'modified': '修改', 'removed': '删除'}[file['status']]
                    print(f'{label}  {file["path"]}' + ('（脚本）' if file['is_script'] else ''))
                    if 'diff' in result and file['preview']:
                        print(file['preview'].rstrip())
                    if file['truncated']:
                        print('  部分内容已省略。')
                for item in result.get('blocked', []):
                    print(f'不上传 {item["path"]}：{item["reason"]}')
                if result.get('action'):
                    print({'accept': '将接受建议并上架新版。', 'reject': '将拒绝这条建议。',
                           'withdraw': '将撤回这条建议，原作者就看不到了。'}[result['action']])
            elif args.team_command == 'verify':
                print(result['message'])
                for item in result['blocked']:
                    print(f'  未核对 {item["path"]}：{item["reason"]}')
            elif args.team_command in {'deliverable', 'deliverable-remove'}:
                print(result['message'])
                for item in result.get('blocked', []):
                    print(f'  不上传 {item["path"]}：{item["reason"]}')
                if result.get('external'):
                    print('  网页里有外网地址，演示时不会加载：' + '、'.join(result['external']))
            elif args.team_command in {'doc', 'doc-remove'}:
                print(result['message'])
                if args.team_command == 'doc' and result.get('id'):
                    print(f'  文档编号：{result["id"]}')
                for warning in result.get('warnings', []):
                    print(f'  提醒：{warning}')
                for item in result.get('blocked', []):
                    print(f'  不上传 {item["path"]}：{item["reason"]}')
            elif args.team_command == 'doc-list':
                if not result['docs_supported']:
                    print(team.DOCS_UNSUPPORTED)
                elif not result['docs']:
                    print('团队分享站里还没有分享文档。')
                else:
                    for row in result['docs']:
                        cat = f'[{row["category"]}] ' if row.get('category') else ''
                        print(f'{cat}{row["title"]}（编号：{row["id"]}，{row["member"]["name"]} 发布，{row["updated_at"][:10]}）')
            elif args.team_command == 'doc-show':
                cat = f'[{result["category"]}] ' if result.get('category') else ''
                print(f'{cat}{result["title"]}（编号：{result["id"]}，{result["member"]["name"]} 发布，'
                      f'更新于 {local_time(result["updated_at"])}）')
                if result.get('summary'):
                    print('摘要：' + result['summary'])
                print()
                print(result['content'].rstrip())
                if result['files']:
                    print()
                    print(f'附件 {len(result["files"])} 个：')
                    for file in result['files']:
                        print(f'  {file["path"]}（{file["size"] / 1024:.1f} KB）')
                print()
                print(f'查看留言：skill-pilot team comments doc {result["id"]}')
            elif args.team_command == 'deliverable-list':
                if not result['deliverables']:
                    print('团队分享站里还没有成品。')
                for row in result['deliverables']:
                    version = f' {row["version"]}' if row.get('version') else ''
                    print(f'{row["title"]}{version}（编号：{row["id"]}，{row["member"]["name"]} 上架，'
                          f'{row["updated_at"][:10]}）' + (f'  {row["summary"]}' if row.get('summary') else ''))
            elif args.team_command == 'comments':
                if not result['discussions_supported']:
                    print(team.DISCUSSIONS_UNSUPPORTED)
                elif args.type is None:
                    if not result['targets']:
                        print('讨论区里还没有留言。')
                    for row in result['targets']:
                        print(f'{team.DISCUSSION_LABELS[row["target_type"]]}「{named(row["title"], row["name"])}」：'
                              f'{row["count"]} 条留言（skill-pilot team comments {row["target_type"]} {row["name"]}）')
                elif not result['comments']:
                    print(f'「{result["title"]}」下还没有留言。')
                else:
                    print(f'「{result["title"]}」的讨论，共 {result["count"]} 条：')
                    for row in result['comments']:
                        print()
                        print(f'{row["author"]["name"]}  {local_time(row["created_at"])}  编号 {row["id"]}' +
                              ('（可删除）' if row['can_delete'] else ''))
                        if row['reply_to_deleted']:
                            print('  回复的留言已删除')
                        elif row['reply_to_id']:
                            print(f'  回复 {row["reply_to_author"]}：{row["reply_to_excerpt"]}')
                        for line in row['body'].splitlines():
                            print('  ' + line)
            elif args.team_command == 'comment':
                print(result['message'])
                print('  ' + (result['body'] if 'body' in result else result['comment']['body']).replace('\n', '\n  '))
                if 'comment' in result:
                    print(f'  留言编号：{result["comment"]["id"]}')
            elif args.team_command == 'comment-delete':
                print(result['message'])
            elif args.team_command == 'list':
                for card in result['cards']:
                    authors = '、'.join(dict.fromkeys(row['member']['name'] for row in card['listings']))
                    local = card['local']
                    print(f'{named(card.get("title"), card["name"])}：{authors} 上架；{local["label"]}' +
                          (f'，{local["reason"]}' if local['status'] == 'blocked' else ''))
                if not result['cards']:
                    print('团队商店里还没有技能。')
            elif args.team_command == 'publish':
                print(result['message'])
                for row in result['listings']:
                    files = row['files']
                    line = named(row['title'], row['name']) + '：'
                    line += ('飞书官方技能，同事按官方方式装' if row['kind'] == 'lark' else
                             row['download_note'] if 'download_note' in row else
                             f'上传 {files["count"]} 个文件，共 {files["size"] / 1024:.1f} KB')
                    if row['auto']:
                        line += '；因为 ' + '、'.join(row['auto']) + ' 需要它，一起上架'
                    if row['requires']:
                        line += '；需要 ' + '、'.join(row['requires'])
                    if row.get('replaces'):
                        line += '；替代旧技能：' + '、'.join(row['replaces'])
                        if row.get('replacement_note'):
                            line += f'（{row["replacement_note"]}）'
                    print(line)
                    for item in files['blocked']:
                        print(f'  不上传 {item["path"]}：{item["reason"]}')
                for row in result['detected']:
                    print(f'看说明 {row["skill"]} 可能需要 {row["requires"]}' +
                          (f'，已算作依赖；不对的话加 --no-require {row["skill"]}={row["requires"]}' if row['adopted'] else '，已取消'))
                for row in result['errors']:
                    print(f'不能上架 {row["name"]}：{row["reason"]}')
                for pack in result['packs']:
                    print(f'技能包「{pack["title"]}」：' + '、'.join(pack['skills']) + ('（已有）' if pack['existing'] else '（新建）') +
                          (f'；不要的话加 --skip-pack {pack["id"]}' if not args.yes and not pack.get('requested') else ''))
            else:
                print(result['message'])
                if result.get('replacement_note'):
                    print(f'  替代说明：{result["replacement_note"]}')
                for item in result.get('replaced_local', []):
                    where = ('启用中：' + '、'.join(item['agent_names']) if item['status'] == 'active' and item.get('agent_names')
                             else '已撤下' if item['status'] == 'withdrawn'
                             else '在技能库中（未启用）' if item['status'] == 'idle'
                             else '外部维护' if item['status'] == 'external'
                             else '未纳入统一管理')
                    detail = f'  本机旧版：{named(item.get("title"), item["name"])}（{where}）'
                    if item.get('blocked_reason'):
                        detail += f' — {item["blocked_reason"]}'
                    print(detail)
                if result.get('operations'):
                    print('可以撤销：' + '；'.join('skill-pilot undo ' + i for i in reversed(result['operations'])))
            if result.get('needs_confirmation'):
                if not args.json:
                    code = result.get('omission_code')
                    if code:
                        print(f'如果同意省略这些文件，请加 --yes --allow-omissions {code} 执行。')
                    elif getattr(args, 'allow_omissions', ''):
                        print('省略名单已变化。请重新核对，确认后只加 --yes。')
                    elif not (args.team_command == 'review' and args.merged is not None and result.get('blocked')):
                        print('请核对后加 --yes 执行。')
                raise SystemExit(2)
            if result.get('matches') is False or (args.team_command == 'publish' and not result['listings']):
                raise SystemExit(1)
        except (ValueError, OSError, KeyError, TypeError) as error:
            fail(error)
        return
    if args.command in {'check-updates', 'update'}:
        from . import updates
        review = None
        keep_review = bool(args.command == 'update' and args.review)
        try:
            if args.command == 'update' and not args.yes:
                raise ValueError('更新需要用户明确同意，请先检查，再加 --yes 执行。')
            if args.command == 'update' and args.review:
                import re
                if not re.fullmatch(r'skill-pilot-updates-[A-Za-z0-9_-]+', args.review):
                    raise ValueError('合并预览编号不正确。')
                directory = Path(tempfile.gettempdir()) / args.review
                review = json.loads((directory / 'review.json').read_text())
                if review['home'] != str(target_home()) or Path(review['temporary']).resolve() != directory.resolve():
                    raise ValueError('这份合并预览不属于当前目录。')
            else:
                review = updates.check()
            if args.command == 'check-updates':
                result = updates.public(review)
            else:
                choice = args.choice or ('merge' if args.merge_id else None)
                choices = {name: choice for name in args.skills} if choice else {}
                if args.choice == 'merge' and not args.review:
                    previews = [updates.prepare_merge(review, name) for name in args.skills]
                    result = {'needs_confirmation': True, 'review_id': review['id'], 'merges': previews,
                              'message': '合并结果已生成，文件未改动。看过对比后，用 --review 和 --merge-id 再确认。'}
                    (Path(review['temporary']) / 'review.json').write_text(json.dumps(review, ensure_ascii=False))
                    keep_review = True
                else:
                    result = updates.apply(review, args.skills, choices, True,
                                           dict(item.split('=', 1) for item in args.merge_id), args.confirm_lark_cli)
                    keep_review = False
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            elif args.command == 'check-updates':
                print(f'发现 {result["update_count"]} 个技能有更新。')
                for row in result['skills']:
                    if row['has_update']:
                        print(f'{row["name"]}：{row.get("updated_at", "")}，{row["file_count"]} 个文件，'
                              f'新增 {row["added_lines"]} 行，删除 {row["removed_lines"]} 行' +
                              ('；你改过' if row['local_modified'] else '；本机没改过') +
                              ('；脚本或执行权限有变化，请先看' if row['script_files'] else ''))
                if result['lark']:
                    print(result['lark']['message'])
                for error in result['errors']:
                    print(error['name'] + '：' + error['error'])
            else:
                print(result['message'])
                for failed in result.get('failed', []):
                    print(failed['name'] + '：' + failed['error'])
                for merge in result.get('merges', []):
                    print(merge['name'] + '：' + merge['explanation'] + '\n' + merge['comparison'])
                    print('--review ' + result['review_id'] + ' --merge-id ' + merge['name'] + '=' + merge['merge_id'])
            if result.get('needs_confirmation'):
                raise SystemExit(2)
            if args.command == 'check-updates' and result['errors']:
                raise SystemExit(1)
            if args.command == 'update' and result.get('failed'):
                raise SystemExit(1)
        except (ValueError, OSError, KeyError, TypeError) as error:
            fail(error)
        finally:
            if review and not keep_review:
                rmtree(review['temporary'], ignore_errors=True)
        return
    if args.command == 'project':
        try:
            action = args.project_command
            if action == 'list':
                result = {'projects': operations.table()['projects']}
            else:
                options = ({'path': args.location, 'name': args.name} if action == 'add' else
                           {'project': args.location})
                result = projects.manage(action, target_home(), confirmed=args.yes, **options)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            elif action == 'list':
                for row in result['projects']:
                    status = '，未找到文件夹' if row['missing'] else ''
                    copies = sum(e['state'] != 'managed' for e in row['copies'])
                    print(f'{row["name"]}（{row["id"]}） {row["path"]}，{row["count"]} 个技能，'
                          f'约 {row["description_tokens"]} Token，{copies} 个独立副本{status}')
            else:
                print(f'{result["message"]}「{result["project"]["name"]}」')
                for warning in result['warnings']:
                    print(warning)
                if result.get('needs_confirmation'):
                    print('请核对后加 --yes 执行。')
            if result.get('needs_confirmation'):
                raise SystemExit(2)
        except (ValueError, OSError, KeyError, TypeError) as error:
            fail(error)
        return
    if args.command in {'status', 'list', 'assign', 'unassign', 'absorb', 'install', 'log', 'undo', 'release'}:
        try:
            if args.command == 'release':
                from . import external
                data = external.release(args.skill, confirmed=args.yes)
            elif args.command in {'status', 'list'}:
                data = operations.table()
                if args.command == 'list':
                    if args.agent and args.agent not in {a['id'] for a in data['agents']}:
                        raise ValueError('这个 Agent 还没有接入。')
                    project = projects.find(data['projects'], args.project) if args.project else None
                    data = {'agent': args.agent, 'skills': [s for s in data['skills']
                            if (not args.agent or args.agent in s['assigned_agents']) and
                            (not project or project['id'] in s['assigned_projects'])]}
                    if project:
                        data['project'] = project
            elif args.command in {'assign', 'unassign'}:
                enabled = args.command == 'assign'
                changes = [{'skill': args.skill, 'agent': args.agent, 'enabled': enabled}] if args.agent else []
                if args.project:
                    changes.append({'skill': args.skill, 'project': args.project, 'enabled': enabled,
                                    'withdraw_global': enabled and args.withdraw_global})
                confirm_external = getattr(args, 'confirm_external', False)
                data = operations.apply_assign(changes, confirmed=args.yes or confirm_external,
                                               confirm_external=confirm_external,
                                               review_external=args.command == 'assign')
            elif args.command == 'absorb':
                from .web.server import preview_absorb
                if not args.yes:
                    data = preview_absorb(selected=args.path)
                else:
                    choices = {}
                    for value in args.choose:
                        name, separator, choice = value.partition('=')
                        if not separator or not name or not choice or name in choices:
                            raise ValueError('保留版本请写成 技能=store 或 技能=副本相对路径，每个技能只选一次。')
                        choices[name] = choice
                    data = operations.absorb(all_skills=args.all, selected=args.path, expected=args.revision, choices=choices)
            elif args.command == 'install':
                if '://' in args.source:
                    from .sources.github import inspect
                    review = inspect(args.source)
                else:
                    review = operations.inspect_local(args.source)
                try:
                    if not review['skills']:
                        raise ValueError('这个位置没有找到技能。')
                    names = args.skill or [s['name'] for s in review['skills']]
                    data = operations.install(review, names, args.agent, confirmed=args.yes, project=args.project)
                    if review.get('notes'):
                        data['reasons'] = review['notes'] + data.get('reasons', [])
                    if data.get('conflicts'):
                        from .web.server import compare_files
                        for conflict in data['conflicts']:
                            if 'existing' in conflict:
                                conflict['comparison'] = compare_files(Path(conflict['existing']), Path(conflict['incoming']))
                finally:
                    if 'temporary' in review:
                        rmtree(review['temporary'])
            elif args.command == 'log':
                data = operations.history()
            else:
                data = operations.undo(args.id)
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            elif args.command == 'status':
                for agent in data['agents']:
                    print(f'{agent["name"]}：{agent["count"]} 个技能，约 {agent["description_tokens"]:,} Token；{agent["activation"]}')
                print(f'发现 {len({s["name"] for s in data["new_skills"]})} 个未纳入管理的新技能。')
                if data['changed_skills']:
                    print(f'{len({s["name"] for s in data["changed_skills"]})} 个已有技能出现外部副本，请核对。')
            elif args.command == 'list':
                for skill in data['skills']:
                    print(skill['name'] + '：' + skill['description'])
            elif args.command == 'log':
                for record in data:
                    print(f'{record["time"]} {record["message"]}（{"、".join(record["agents"])}） 编号 {record["id"]}' + (' 已撤销' if record['undone'] else ''))
            else:
                print(data['message'])
                if args.command == 'install' and not args.yes:
                    for skill in data.get('skills', []):
                        print(skill['name'] + '：' + skill['description'])
                for line in data.get('reasons', []) + data.get('dependency_warnings', []):
                    print(line)
                for warning in data.get('path_warnings', []):
                    print('受影响的文件：' + warning['file'])
                releases = data.get('release_warnings', [])
                for warning in releases:
                    print(warning['message'])
                if data.get('needs_confirmation'):
                    flag = '--confirm-external' if releases else '--yes'
                    print(f'请核对上述影响，加 {flag} 执行。')
                for conflict in data.get('conflicts', []):
                    print(conflict.get('name', conflict.get('skill', '')) + '：' + conflict['message'])
                    if conflict.get('comparison'):
                        print(conflict['comparison'])
                    for option in conflict.get('options', []):
                        print('保留版本：--choose ' + conflict['name'] + '=' + option['value'])
                        if option.get('comparison'):
                            print(option['comparison'])
                if args.command == 'absorb' and data.get('revision'):
                    print('核对编号：--revision ' + data['revision'])
            if isinstance(data, dict) and (data.get('needs_confirmation') or data.get('conflicts')):
                raise SystemExit(2)
            return
        except (ValueError, OSError, KeyError, TypeError) as error:
            fail(error)
    if args.command == "scan":
        data = scan()
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print("本次只读取文件。" + data["count_basis"])
            for agent in data["agents"]:
                if agent["visible_skill_count"] is None:
                    state = {"ignored": "已忽略", "discovered": "已发现，尚未接入"}.get(agent["status"], "可见数量暂时无法确认")
                    print(f'{agent["name"]}：{state}')
                else:
                    print(f'{agent["name"]}：{agent["visible_skill_count"]} 个，约 {agent["description_tokens"]:,} Token')
            print(f'发现 {len(data["conflicts"])} 组同名不同内容的技能。')
    elif args.command == "ui":
        from .web.server import run
        run(json_output=args.json)
    else:
        try:
            if args.command == "migrate":
                if args.apply and not args.plan_id:
                    parser.error("执行整理需要先预览，并提供 --plan-id。")
                review = json.loads(open(args.choices).read()) if args.choices else {}
                if not isinstance(review, dict):
                    raise ValueError("核对结果的格式不对，请使用含 choices 和 sources 的对象。")
                data = (preview(agent_ids=args.agents) if args.plan else
                        apply(args.plan_id, agent_ids=args.agents, choices=review.get("choices"), sources=review.get("sources")))
            elif args.command == "backups":
                data = backups()
            else:
                data = restore(args.backup_id)
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            elif args.command == "migrate" and args.plan:
                print(f"整理预览：{len(data['skills'])} 个技能，{len(data['conflicts'])} 组版本差异。")
                print("要接入的 Agent：" + "、".join(data["agents"]))
                for skill in data["conflicts"]:
                    option = next(o for o in skill["options"] if o["id"] == skill["default"])
                    print(f"{skill['name']}：{option['path']}；{skill['reason']}")
                for agent, before in data["before"].items():
                    print(f"{agent}：可调用 {len(before['available'])} → {len(data['after'][agent]['available'])} 个")
                print(f"预览编号：{data['plan_id']}。文件未改动；确认执行需带上这个编号。")
            elif args.command == "backups":
                for item in data:
                    print(item["backup_id"] + "：整理前的备份")
                if not data:
                    print("还没有整理备份。")
            else:
                print(data["message"])
        except (ValueError, OSError) as error:
            fail(error)
