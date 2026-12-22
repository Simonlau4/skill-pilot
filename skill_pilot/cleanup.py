"""Manual withdrawal, deletion and reversible restoration of registered skills."""
from datetime import datetime, timezone

from . import labels, normalization, operations, projects
from .sources import normalize
from .store import remove
from .sync import reconcile_assignments


def list_withdrawn(home=None):
    home, registry, agents = operations.load(home)
    return {'revision': operations.revision(home, agents), 'write_allowed': operations.write_allowed(home),
            'withdrawn': [{'name': name, 'previous_agents': skill.get('withdrawn_agents', []),
                           'withdrawn_at': skill.get('withdrawn_at'),
                           **({'previous_projects': skill['withdrawn_projects']} if skill.get('withdrawn_projects') else {})}
                          for name, skill in sorted(registry['skills'].items()) if skill.get('withdrawn')]}


def _preview_common(names, home, *, verb, check_skill):
    home, registry, agents = operations.load(home)
    if not isinstance(names, list) or not names or any(not isinstance(n, str) for n in names):
        raise ValueError(f'请选择要{verb}的技能，名称需放在列表中。')
    selected = sorted(set(names))
    for name in selected:
        if name not in registry['skills']:
            raise ValueError(f'技能库里没有「{name}」，请刷新后再选择。')
        check_skill(name, registry['skills'][name])
    titles = {name: label['title'] for group in labels.read(home)
              for name, label in group['skills'].items()}
    project_map = projects.assigned_map(home)
    warnings = [f'「{titles.get(name, name)}」还要用「{titles.get(dependency, dependency)}」，{verb}后它可能用不了。'
                for name, skill in sorted(registry['skills'].items())
                if name not in selected and projects.in_use(name, skill, project_map)
                for dependency in sorted(set(skill.get('requires', [])) & set(selected))]
    removed = sorted({entry for name in selected for entry in registry['skills'][name]['entries']})
    return home, registry, agents, {
        'skills': selected,
        **({'project_assignments': {n: project_map[n] for n in selected if n in project_map}}
           if any(n in project_map for n in selected) else {}),
        'dependency_warnings': warnings,
        'path_warnings': operations.path_warnings(removed, home),
        'revision': operations.revision(home, agents),
    }


def _run_checked(names, confirmed, home, expected, review_check, locked_check, preview_fn, message_fn, mutate_fn):
    home, registry, agents = operations.load(home)
    operations.guard(home / '.skill-pilot', home)
    view = preview_fn(names, home)
    if expected is not None and expected != view['revision']:
        raise ValueError('目录内容已经变了，请刷新后重新核对。')
    if review_check:
        attention = review_check(view)
        if attention:
            return attention
    if confirmed is not True:
        return {'needs_confirmation': True, **view}
    selected = view['skills']
    def check_expected():
        _, current, current_agents = operations.load(home)
        target_rev = expected if expected is not None else view['revision']
        if operations.revision(home, current_agents) != target_rev:
            raise ValueError('目录内容已经变了，请刷新后重新核对。')
        if locked_check:
            locked_check(current, current_agents)
        return current
    return operations._run(home, registry, agents, check_expected if locked_check else view['revision'],
                           message_fn(selected), lambda current, checked: mutate_fn(home, view, selected, current, checked))


def preview(names, home=None):
    project_map = projects.assigned_map(operations.load(home)[0])
    def check_skill(name, skill):
        if skill.get('withdrawn'):
            raise ValueError(f'「{name}」已经撤下，请到已撤下列表恢复。')
        if not projects.in_use(name, skill, project_map):
            raise ValueError(f'「{name}」目前没有分配，不能撤下。')
    _, _, _, view = _preview_common(names, home, verb='撤下', check_skill=check_skill)
    scope = '所有使用位置' if view.get('project_assignments') else '所有 Agent '
    return {**view, 'message': f'从{scope}撤下 {len(view["skills"])} 个技能'}


def apply(names, confirmed=False, home=None, expected=None, review_check=None, locked_check=None):
    def mutate(home, view, selected, current, checked):
        project_map = projects.assigned_map(home)
        projects.withdraw(home, current, selected)
        now = datetime.now(timezone.utc).isoformat()
        for name in selected:
            skill = current['skills'][name]
            if name in project_map:
                skill['withdrawn_projects'] = project_map[name]
            else:
                skill.pop('withdrawn_projects', None)
            skill.update(withdrawn=True, withdrawn_at=now, withdrawn_agents=list(skill['assigned_agents']),
                         withdrawn_entries=list(skill['entries']), assigned_agents=[])
        reconcile_assignments(current, home, checked, selected)
        return selected, [], {'withdrawn': selected, 'path_warnings': view['path_warnings'],
                              'dependency_warnings': view['dependency_warnings']}
    return _run_checked(names, confirmed, home, expected, review_check, locked_check,
                        preview, lambda selected: f'撤下了 {len(selected)} 个技能', mutate)


def delete_preview(names, home=None):
    def check_skill(name, _skill):
        if name == 'skill-pilot':
            raise ValueError('Skill Pilot 自带的技能只能撤下，不能删除。请取消勾选后再删除。')
    home, registry, _, view = _preview_common(names, home, verb='删除', check_skill=check_skill)
    selected = view['skills']
    return {**view, 'message': f'删除 {len(selected)} 个技能',
            'irreplaceable': [name for name in selected
                              if normalize(registry['skills'][name]['source'])['kind'] == 'skip' or
                              normalization.tree(home / '.skill-pilot/store' / name) !=
                              normalization.tree(home / '.skill-pilot/bases' / name)]}


def delete(names, confirmed=False, home=None, expected=None, review_check=None, locked_check=None):
    def mutate(home, view, selected, current, checked):
        projects.withdraw(home, current, selected)
        for name in selected:
            current['skills'][name]['assigned_agents'] = []
        reconcile_assignments(current, home, checked, selected)
        for name in selected:
            for relative in ('store/' + name, 'bases/' + name, 'store/.skill-pilot-state/' + name + '.json'):
                remove(home / '.skill-pilot' / relative, checked)
            del current['skills'][name]
        changed = set(selected)
        for name, skill in current['skills'].items():
            if set(skill.get('requires', [])) & set(selected):
                skill['requires'] = [n for n in skill['requires'] if n not in selected]
                changed.add(name)
        return sorted(changed), selected, {'deleted': selected, 'dependency_warnings': view['dependency_warnings'],
                                           'path_warnings': view['path_warnings'], 'irreplaceable': view['irreplaceable']}
    return _run_checked(names, confirmed, home, expected, review_check, locked_check,
                        delete_preview, lambda selected: f'删除了 {len(selected)} 个技能', mutate)


def restore(names, home=None, expected=None):
    home, registry, agents = operations.load(home)
    operations.guard(home/'.skill-pilot',home)
    names = sorted(set(names))
    if not names or any(n not in registry['skills'] or not registry['skills'][n].get('withdrawn') for n in names):
        raise ValueError('请选择已撤下的技能。')
    changes = [{'skill':n,'agent':a,'enabled':True} for n in names for a in registry['skills'][n].get('withdrawn_agents',[])]
    plan = operations.assignment_plan(registry,agents,changes,home)
    registered = {r['id'] for r in projects.load(home)}
    project_changes = [{'skill': n, 'project': p, 'enabled': True} for n in names
                       for p in registry['skills'][n].get('withdrawn_projects', []) if p in registered]
    def mutate(current, checked):
        current.update(plan['registry'])
        for name in names:
            current['skills'][name].pop('withdrawn',None)
            current['skills'][name].pop('withdrawn_at',None)
        changed = sorted(set(names)|set(plan['changed']))
        reconcile_assignments(current,home,checked,changed,{n:current['skills'][n]['withdrawn_entries'] for n in names})
        if project_changes:
            rows, touched, project_names, review = projects.plan_assign(home, current, project_changes)
            if review['conflicts']:
                raise ValueError(review['conflicts'][0]['message'])
            projects.apply_plan(home, current, rows, touched, project_names)
            changed = sorted(set(changed) | set(project_names))
        return changed, [], {'restored':names,'reasons':plan['reasons']}
    return operations._run(home,registry,agents,expected or operations.revision(home,agents),f'恢复了 {len(names)} 个已撤下的技能',mutate)
