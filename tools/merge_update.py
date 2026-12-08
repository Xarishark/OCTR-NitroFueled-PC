#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Merges a dumped update into the base game without copying it: the game folder SacredFire runs.

    python tools/merge_update.py <base game folder> <update folder> <merged folder>

The merged folder holds the base game's files with the update's files over them (eboot.bin and
sce_sys included), as hard links to the originals: no extra disk space, and the two dumps stay as
they are. Hard links need the three folders on one drive; across drives the files are copied.
The game never writes to its own folder (/app0 is read-only in the runtime), so the originals are
not changed through the links.

Dumps extracted with PS4 PKG Tool keep the files in Image0/ and the sce_sys files in Sc0/; such a
folder is read in that layout and merged into the usual one (Image0/* at the root, Sc0/* in
sce_sys/), as the launcher does.

Options for launchers that run this as a setup step (RecompLauncher's `prepare`), all off by
default: --progress prints `progress <0 to 1> <text>` lines as the files are merged, and --check
runs scripts/game_check.py on the merged folder and fails with its one-line reason when the game
is not one this port runs. --game=<base> and --update=<update> stand in for the first two
arguments. --done=<file> is written once the merge (and the check) finished, and removed before a
merge starts; while it is there and the merged folder has its eboot.bin, a run given the same two
folders, or none, merges nothing and reports the game as already set up:

    python tools/merge_update.py --game=<base> --update=<update> --done=<file> <merged folder>
"""
import argparse
import os
import shutil
import sys
from pathlib import Path


def link_or_copy(source, target, counts):
    if target.exists():
        target.unlink()
    try:
        os.link(source, target)
        counts['linked'] += 1
    except OSError:
        shutil.copy2(source, target)
        counts['copied'] += 1


def layout(folder):
    """The (source, destination prefix) trees of a dump, or None when it has no game. A folder
    fixed by hand (eboot.bin copied next to Image0) counts as flat only with sce_module in it."""
    folder = Path(folder)
    image = folder / 'Image0'
    flat = (folder / 'eboot.bin').is_file() and (folder / 'sce_sys/param.sfo').is_file()
    if flat and (not (image / 'eboot.bin').is_file() or (folder / 'sce_module').is_dir()):
        return [(folder, Path())]
    if not (image / 'eboot.bin').is_file():
        return None
    for sys_dir in (image / 'sce_sys', folder / 'Sc0', folder / 'sce_sys'):
        if (sys_dir / 'param.sfo').is_file():
            return [(image, Path())] + ([] if sys_dir == image / 'sce_sys' else [(sys_dir, Path('sce_sys'))])
    return None


def add_tree(root, out, counts, replaced=None, prefix=Path(), tick=None):
    for directory, _subdirs, files in os.walk(root):
        relative = prefix / Path(directory).relative_to(root)
        (out / relative).mkdir(parents=True, exist_ok=True)
        for name in files:
            target = out / relative / name
            if replaced is not None and target.exists():
                replaced.append(str(relative / name))
            link_or_copy(Path(directory) / name, target, counts)
            if tick:
                tick()


def count_files(root):
    total = 0
    for _directory, _subdirs, files in os.walk(root):
        total += len(files)
    return total


def progress(fraction, text):
    print(f'progress {fraction:.2f} {text}', flush=True)


def make_tick(total):
    """Reports every 200 files: a game has tens of thousands, and a line each would flood the log."""
    done = 0

    def tick():
        nonlocal done
        done += 1
        if done % 200 and done != total:
            return
        # The last 5% is left for the game check.
        progress(0.95 * done / total, f'Linking game files ({done} of {total})')
    return tick


def check_game(out):
    """The same check run.py makes at start, so a wrong region or a missing update shows in setup."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    import game_check
    found = game_check.problem(out)
    if found:
        sys.exit('Unsupported game files: ' + game_check.explain(*found))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('base', type=Path, nargs='?')
    p.add_argument('update', type=Path, nargs='?')
    p.add_argument('out', type=Path)
    p.add_argument('--game', dest='game', help='the base game folder (instead of the first argument)')
    p.add_argument('--update', dest='update_dir', help='the update folder (instead of the second argument)')
    p.add_argument('--done', type=Path, help='written once the merge finished; with it, an unchanged rerun merges nothing')
    p.add_argument('--progress', action='store_true', help='print "progress 0.4 text" lines')
    p.add_argument('--check', action='store_true', help='fail unless the merged folder is a supported game')
    a = p.parse_args()
    # An empty --game= or --update= (a launcher leaving the path out) counts as not given.
    a.base = a.base or (Path(a.game) if a.game else None)
    a.update = a.update or (Path(a.update_dir) if a.update_dir else None)
    sources = f'{a.base and a.base.resolve()}\n{a.update and a.update.resolve()}\n'
    if a.done and a.done.is_file() and (a.out / 'eboot.bin').is_file() and (
            a.base is None and a.update is None or a.done.read_text(encoding='utf-8') == sources):
        if a.progress:
            progress(1, 'Already set up')
        print(f'{a.out} is already merged')
        return
    if a.base is None or a.update is None:
        sys.exit('Pick the base game folder and the 1.21 update folder')
    if a.done:
        a.done.unlink(missing_ok=True)
    trees = {}
    for folder in (a.base, a.update):
        trees[folder] = layout(folder)
        if trees[folder] is None:
            sys.exit(f'No eboot.bin and sce_sys/param.sfo (nor Image0 and Sc0) in {folder}')
    if a.out.resolve() in (a.base.resolve(), a.update.resolve()):
        sys.exit('The merged folder must be a new folder')
    a.out.mkdir(parents=True, exist_ok=True)
    counts = {'linked': 0, 'copied': 0}
    replaced = []
    tick = None
    if a.progress:
        total = sum(count_files(root) for root, _prefix in trees[a.base] + trees[a.update])
        tick = make_tick(max(total, 1))
    for root, prefix in trees[a.base]:
        add_tree(root, a.out, counts, prefix=prefix, tick=tick)
    for root, prefix in trees[a.update]:
        add_tree(root, a.out, counts, replaced, prefix, tick)
    if a.progress:
        progress(0.95, 'Checking the game files')
    if a.check:
        check_game(a.out)
    if a.done:
        a.done.write_text(sources, encoding='utf-8')
    if a.progress:
        progress(1, 'Game files ready')
    print(f'Merged {a.update} over {a.base} into {a.out}: {counts["linked"]} files linked, '
          f'{counts["copied"]} copied, {len(replaced)} replaced by the update')


if __name__ == '__main__':
    main()
