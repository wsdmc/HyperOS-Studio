#!/usr/bin/env python3
"""Resolve concrete vendor/ODM label conflicts only with current-base evidence."""
from pathlib import Path
import argparse,json,re,sys

class ReconcileError(ValueError):
    pass

def entries(text):
    result={}
    for number,line in enumerate(text.splitlines(),1):
        fields=line.split()
        if not fields or fields[0].startswith('#'):
            continue
        if len(fields) not in (2,3):
            raise ReconcileError('Unsupported file context: '+line)
        key=fields[0].replace('\\','')
        result.setdefault(key,[]).append((number,line,tuple(fields[1:])))
    return result

def concrete_path(root,key):
    parts=key.lstrip('/').split('/')
    if any(part in ('.','..') for part in parts):
        raise ReconcileError('Unsafe concrete context path: '+key)
    path=root.joinpath(*parts)
    cursor=path
    while cursor!=root:
        if cursor.is_symlink():
            raise ReconcileError('Concrete evidence path contains a symlink: '+key)
        cursor=cursor.parent
    if not path.resolve().is_relative_to(root):
        raise ReconcileError('Concrete context path escaped evidence root: '+key)
    return path

def metadata_entries(paths):
    result={}
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ReconcileError('Invalid metadata evidence: '+str(path))
        for key,rows in entries(path.read_text()).items():
            result.setdefault(key,[]).extend(rows)
    return result

def reconcile_file_context_conflicts(text, project, base_root, metadata_paths, report):
    """Return candidate text; never write project or evidence sources."""
    project=Path(project).resolve(strict=True)
    base_root=Path(base_root).resolve(strict=True) if base_root else None
    grouped=entries(text)
    conflicts={key:rows for key,rows in grouped.items() if len({row[2] for row in rows})>1}
    report.update(conflicts_found=len(conflicts),resolved=[],unresolved=[])
    if not conflicts:
        return text
    if base_root is None:
        raise ReconcileError('Current-base evidence is required for conflicting file labels')
    current=metadata_entries([Path(p) for p in metadata_paths])
    original={}
    for part in ('vendor','odm'):
        folder=base_root/part/'etc/selinux'
        for path in folder.glob('*file_contexts'):
            if path.is_symlink():
                raise ReconcileError('Symlink base context evidence: '+str(path))
            for key,rows in entries(path.read_text()).items():
                original.setdefault(key,[]).extend(rows)
    remove=set()
    for key,rows in conflicts.items():
        if not re.fullmatch(r'/(?:vendor|odm)/(?:[A-Za-z0-9_.@+-]+/)*[A-Za-z0-9_.@+-]+',key):
            raise ReconcileError('Conflict selector is not a concrete vendor/ODM path: '+key)
        candidates={row[2] for row in rows}
        base_values={row[2] for row in original.get(key,[])}
        if len(base_values)!=1 or not base_values<=candidates:
            raise ReconcileError('Base lacks a unique existing candidate label: '+key)
        selected=next(iter(base_values))
        target_file=concrete_path(project,key)
        base_file=concrete_path(base_root,key)
        if target_file.is_symlink() or base_file.is_symlink():
            raise ReconcileError('Concrete evidence path is a symlink: '+key)
        metadata_values={row[2] for row in current.get(key,[])}
        if target_file.exists():
            if not target_file.is_file() or metadata_values!={selected}:
                raise ReconcileError('Existing target lacks matching unique packing metadata: '+key)
            reason='current_packing_metadata_and_base_context'
        else:
            if base_file.exists() or metadata_values:
                raise ReconcileError('Absent target conflicts with file/metadata evidence: '+key)
            reason='absent_in_target_and_current_base_without_packing_entry'
        keep=next(row[0] for row in rows if row[2]==selected)
        remove.update(row[0] for row in rows if row[0]!=keep)
        report['resolved'].append(dict(path=key,selected=list(selected),reason=reason,
            original=[dict(line=row[0],text=row[1]) for row in rows],
            base=[dict(line=row[0],text=row[1]) for row in original[key]]))
    return ''.join(line for number,line in enumerate(text.splitlines(keepends=True),1) if number not in remove)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contexts',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--project',type=Path,required=True)
    parser.add_argument('--base-root',type=Path)
    parser.add_argument('--metadata',type=Path,action='append',default=[])
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    report={}
    try:
        if args.contexts.is_symlink() or not args.contexts.is_file():
            raise ReconcileError('Invalid context input')
        result=reconcile_file_context_conflicts(args.contexts.read_text(),args.project,args.base_root,args.metadata,report)
        args.output.write_text(result)
        args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    except (OSError,ValueError) as exc:
        report['error']=str(exc)
        report.setdefault('unresolved',[]).append(str(exc))
        args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print('File context evidence: '+str(exc),file=sys.stderr)
        return 1
    return 0

if __name__=='__main__':
    raise SystemExit(main())
