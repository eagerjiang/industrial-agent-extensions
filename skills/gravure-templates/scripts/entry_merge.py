"""Three-way merge for local module upgrades."""
import difflib


def edits(base, version):
    matcher = difflib.SequenceMatcher(None, base, version, autojunk=False)
    return [(start, stop, version[left:right]) for tag, start, stop, left, right
            in matcher.get_opcodes() if tag != 'equal']


def apply_region(base, start, stop, changes):
    result = []
    cursor = start
    for left, right, replacement in changes:
        result.extend(base[cursor:left])
        result.extend(replacement)
        cursor = right
    return result + base[cursor:stop]


def merge_lines(base, local, incoming):
    """Merge source lines without printing any customer code in conflict reports."""
    return merge_parts(base, local, incoming, lambda text: text.splitlines(keepends=True),
                       lambda start, *_: start + 1)


def merge_parts(base, local, incoming, split, describe):
    original = split(base)
    changes = sorted((start, stop, side, replacement)
                     for side, version in enumerate((local, incoming))
                     for start, stop, replacement in edits(original, split(version)))
    merged, baseline, conflicts = [], [], []
    cursor = index = 0
    while index < len(changes):
        start, stop = changes[index][:2]
        sides = [[], []]
        while index < len(changes):
            left, right, side, replacement = changes[index]
            if left >= stop and (left, right) != (start, stop):
                break
            sides[side].append((left, right, replacement))
            stop = max(stop, right)
            index += 1
        old = original[start:stop]
        ours, theirs = [apply_region(original, start, stop, side) for side in sides]
        conflict = ours != old and theirs != old and ours != theirs
        merged.extend(original[cursor:start] + (theirs if ours == old else ours))
        baseline.extend(original[cursor:start] + (old if conflict else theirs))
        if conflict:
            conflicts.append(describe(start, ours, theirs))
        cursor = stop
    return (''.join(merged + original[cursor:]), ''.join(baseline + original[cursor:]), conflicts)
