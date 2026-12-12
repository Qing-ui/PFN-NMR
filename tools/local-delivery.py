"""Prepare the Windows release and preserve a stopped local workspace."""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import sqlite3
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
RELEASE = 'V1.0.0'
CORPUS_REVISION = '0c9150f15cc115a56288-2662-v1'
MODELS = (
    'official_tabpfn3', 'taxonomy_final_97f3497170f5',
    'fragment_final_0519f99bf21f', 'carbon_final_2681f5d9464c',
    'general500k_final_7f833a9ed533',
)
STORAGE_ITEMS = {
    'local', 'jobs', 'fragment-preparations', 'task-preparations',
    'coconut-catalog.json', 'runtime-settings.json', 'hierarchy',
}


def digest(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def json_file(path: Path):
    return json.loads(path.read_text(encoding='utf-8'))


def file_stamp(path: Path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def checked_relative(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or path.as_posix() != name or any(
        part.endswith((' ', '.')) or PureWindowsPath(part).is_reserved()
        or any(ord(c) < 32 or c in '\\:<>"|?*' for c in part) for part in path.parts
    ):
        raise ValueError(f'路径无效：{name}')
    return path


def regular_file(path: Path, root: Path) -> bool:
    return path.is_file() and path.resolve().is_relative_to(root.resolve())


def link_assets(root: Path, source: Path | None, catalog_path: Path | None, copy_weights: bool):
    descriptor_name = Path('storage/coconut-catalog.json')
    destination = root / descriptor_name
    source_descriptor = source / descriptor_name if source is not None else None
    if catalog_path is None and not destination.exists() and source_descriptor is not None and source_descriptor.is_file():
        original = Path(json_file(source_descriptor)['path'])
        if (original / 'catalog.sqlite').is_file() and (original / 'manifest.json').is_file():
            catalog_path = original
    if catalog_path is not None:
        catalog_path = catalog_path.resolve()
        manifest = json_file(catalog_path / 'manifest.json')
        if (manifest.get('status'), manifest.get('revision'), manifest.get('records')) != (
            'ready', CORPUS_REVISION, 738823,
        ):
            raise ValueError('请选择与本版匹配的已准备 COCONUT 库。')
        if not (catalog_path / 'catalog.sqlite').is_file():
            raise ValueError('所选目录缺少 COCONUT 数据库。请选择包含 catalog.sqlite 和 manifest.json 的目录。')
        if destination.exists() and Path(json_file(destination)['path']).resolve() != catalog_path:
            raise ValueError('该工作区已连接另一参考库；请在独立目录安装。')

    assets = []
    missing = []
    for model_id in MODELS if source is not None else ():
        config = json_file(root / 'configs/models' / f'{model_id}.json')['checkpoint']
        relative = checked_relative(config['project_relative_path'])
        if relative.parts[0] != 'models':
            raise ValueError('权重路径必须位于 models 目录。')
        existing, target = source / relative, root / relative
        path = target if target.exists() else existing
        if not path.exists():
            missing.append(model_id)
            continue
        if (not regular_file(path, root if target.exists() else source)
                or path.stat().st_size != config['byte_size'] or digest(path) != config['sha256']):
            raise ValueError(f'{model_id} 的权重缺失或摘要不符。')
        assets.append((existing, target, model_id, config['sha256']))

    if source is not None and not assets:
        raise ValueError('所选目录没有本版可用的权重。请选择包含 models 文件夹的目录。')
    for existing, target, _, expected in assets:
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if copy_weights:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
                stage = Path(handle.name)
            try:
                shutil.copyfile(existing, stage)
                if digest(stage) != expected:
                    raise OSError(f'复制后权重校验失败：{target.name}')
                os.link(stage, target)
            finally:
                stage.unlink(missing_ok=True)
        else:
            try:
                os.link(existing, target)
            except OSError as error:
                raise OSError('无法为权重建立硬链接。可在同一磁盘安装，或显式选择复制权重。') from error

    if catalog_path is not None and not destination.exists():
        descriptor = {'format': 'pfn-installed-corpus-v1', 'path': str(catalog_path)}
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open('x', encoding='utf-8') as out:
            json.dump(descriptor, out, ensure_ascii=False, indent=2)
    return {'corpus_revision': CORPUS_REVISION if destination.is_file() else None,
            'corpus_records': 738823 if destination.is_file() else 0,
            'models': [model_id for _, _, model_id, _ in assets], 'missing_models': missing}


def tree_files(root: Path, entries):
    for relative in entries:
        path = root / relative
        files = sorted(path.rglob('*')) if path.is_dir() else [path]
        for file in files:
            if file.is_symlink() or file.is_junction():
                raise ValueError(f'归档目录中有链接：{file}')
            if regular_file(file, root) and '__pycache__' not in file.parts and file.suffix != '.pyc':
                yield file, file.relative_to(root).as_posix()


def make_archive(destination: Path, files, manifest: dict | None = None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix='.zip.tmp', delete=False) as handle:
        stage = Path(handle.name)
    try:
        with ZipFile(stage, 'w', compression=ZIP_DEFLATED, compresslevel=3) as archive:
            entries = {}
            is_backup = manifest is not None and manifest['format'] == 'pfn-workspace-backup-v1'
            for path, name in files:
                stamp = file_stamp(path)
                entries[name] = {'bytes': stamp[2]}
                if manifest is not None:
                    entries[name]['sha256'] = digest(path)
                if is_backup:
                    entries[name]['source_stamp'] = stamp
                archive.write(path, name, compress_type=ZIP_STORED if path.suffix == '.whl' else ZIP_DEFLATED)
                if file_stamp(path) != stamp:
                    raise OSError(f'归档期间文件已改变：{name}')
            if manifest is not None:
                archive.writestr('pfn-manifest.json', json.dumps({**manifest, 'files': entries}, ensure_ascii=False, indent=2))
        # A hard link publishes a complete archive and refuses to replace existing data.
        os.link(stage, destination)
    finally:
        stage.unlink(missing_ok=True)
    return {'files': len(entries), 'bytes': destination.stat().st_size, 'sha256': digest(destination)}


def bundle(root: Path, archive: Path, wheelhouse: Path | None):
    files = list(tree_files(root, (
        'pyproject.toml', 'requirements-local.lock.txt',
        'install-local.ps1', 'Install-PFN-NMR.cmd', 'start-local.ps1', 'PFN-NMR.cmd',
        'src', 'web', 'configs/features', 'configs/libraries', 'tools/local-delivery.py',
    )))
    files.extend((root / 'configs/models' / f'{model}.json', f'configs/models/{model}.json') for model in MODELS)
    if wheelhouse:
        wheels = sorted(wheelhouse.glob('*.whl'))
        if not wheels:
            raise ValueError('指定的依赖目录中没有 wheel 文件。')
        files.extend((path, f'wheels/{path.name}') for path in wheels)
    return make_archive(archive, files)


def backup(root: Path, archive: Path):
    sys.path.insert(0, str(ROOT / 'src'))
    from pfn_nmr.workspace import WorkspaceLease

    storage = root / 'storage'
    if archive.is_relative_to(storage):
        raise ValueError('备份文件须放在工作区 storage 目录以外。')
    with WorkspaceLease(root):
        if not (storage / 'local/catalog.sqlite').is_file():
            raise ValueError('指定工作区没有本机目录数据库。')
        files = ((path, f'storage/{name}') for path, name in tree_files(storage, sorted(STORAGE_ITEMS)))
        return make_archive(archive, files, {'format': 'pfn-workspace-backup-v1', 'version': RELEASE})


def restore_feature_receipts(stage: Path, entries: dict) -> int:
    """Transfer file identity only for previously ready, content-verified features."""
    def replacement(relative, sha, old_stamp):
        name = 'storage/local/' + relative
        info = entries.get(name, {})
        if info.get('sha256') == sha and info.get('source_stamp') == json.loads(old_stamp):
            return json.dumps(file_stamp(stage / checked_relative(name)))
        return None

    total = 0
    with closing(sqlite3.connect(stage / 'storage/local/catalog.sqlite')) as db, db:
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if {'blocks', 'ready_indexes'} <= tables:
            rows = db.execute('''SELECT block_id, matrix_path, matrix_sha256, matrix_stat_json
                FROM blocks JOIN ready_indexes USING (block_id)''').fetchall()
            for key, relative, sha, previous in rows:
                new = replacement(relative, sha, previous)
                if new is not None:
                    db.execute('UPDATE ready_indexes SET matrix_stat_json=? WHERE block_id=?', (new, key))
                    total += 1
        if 'matrix_feature_sets' in tables:
            rows = db.execute('SELECT feature_id, owner, descriptor_json, file_stat_json FROM matrix_feature_sets').fetchall()
            for key, owner, description, previous in rows:
                sha = json.loads(description)['exchange']['matrix_sha256']
                owner_key = hashlib.sha256(json.dumps(owner, ensure_ascii=False).encode('utf-8')).hexdigest()
                new = replacement(f'matrix-features/{owner_key}/{sha}.npy', sha, previous)
                if new is not None:
                    db.execute('UPDATE matrix_feature_sets SET file_stat_json=? WHERE feature_id=?', (new, key))
                    total += 1
    return total


def restore(root: Path, archive: Path):
    storage = root / 'storage'
    if storage.exists():
        raise FileExistsError('请先将程序解压到新目录，再恢复到其中。目标工作区已有 storage。')
    with tempfile.TemporaryDirectory(dir=root, prefix='.restore-') as tmp, ZipFile(archive) as source:
        stage = Path(tmp)
        value = json.loads(source.read('pfn-manifest.json'))
        entries = value['files']
        if (value.get('format') != 'pfn-workspace-backup-v1'
                or 'storage/local/catalog.sqlite' not in entries
                or sorted(source.namelist()) != sorted(['pfn-manifest.json', *entries])):
            raise ValueError('工作区备份清单或文件列表无效。')
        for name, expected in entries.items():
            path = checked_relative(name)
            if len(path.parts) < 2 or path.parts[0] != 'storage' or path.parts[1] not in STORAGE_ITEMS:
                raise ValueError(f'备份包含未知路径：{name}')
            destination = stage / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.open(name) as src, destination.open('xb') as dest:
                shutil.copyfileobj(src, dest)
            if destination.stat().st_size != expected['bytes'] or digest(destination) != expected['sha256']:
                raise ValueError(f'备份文件校验失败：{name}')
        receipts = restore_feature_receipts(stage, entries)
        (stage / 'storage').rename(storage)
    return {'files': len(entries), 'feature_receipts_restored': receipts, 'workspace': str(root)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    sub = parser.add_subparsers(dest='command', required=True)
    install = sub.add_parser('link-assets')
    install.add_argument('--source', type=Path)
    install.add_argument('--catalog', type=Path)
    install.add_argument('--copy-weights', action='store_true')
    for name in ('bundle', 'backup', 'restore'):
        child = sub.add_parser(name)
        child.add_argument('archive', type=Path)
        if name == 'bundle':
            child.add_argument('--wheelhouse', type=Path)
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    try:
        if args.command == 'link-assets':
            if args.source is None and args.catalog is None:
                raise ValueError('请提供模型所在目录或 COCONUT 库目录。')
            source = args.source.resolve(strict=True) if args.source is not None else None
            result = link_assets(root, source, args.catalog, args.copy_weights)
        elif args.command == 'bundle':
            result = bundle(root, args.archive.resolve(), args.wheelhouse)
        elif args.command == 'backup':
            result = backup(root, args.archive.resolve())
        else:
            result = restore(root, args.archive.resolve())
    except (OSError, ValueError, KeyError, RuntimeError, sqlite3.DatabaseError) as error:
        parser.exit(2, str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
