"""货币战争标准任务与扩展共用的卡框识别。"""

import numpy as np


def gold_card_rectangles(image, roi):
    """返回指定区域内四边完整的金色卡框，坐标相对于整张图。"""
    width, height = image.size
    left, top, right, bottom = (round(v * scale) for v, scale in zip(roi, (width, height, width, height)))
    # 有符号差值与 Python 整数一致，避免 uint8 减法回绕。
    pixels = np.asarray(image.crop((left, top, right, bottom)), dtype=np.int16)
    r, g, b = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    gold = (r >= 160) & (g >= 125) & (r >= g) & (r - b >= 45) & (g - b >= 25)
    ys, xs = np.nonzero(gold)
    horizontal = []
    if xs.size:
        # 按原逐行顺序分组；连续一到两个非金色像素仍属于同一条线。
        starts = np.r_[0, np.flatnonzero((np.diff(ys) != 0) | (np.diff(xs) > 3)) + 1]
        ends = np.r_[starts[1:] - 1, xs.size - 1]
        lengths = xs[ends] - xs[starts]
        accepted = (lengths >= 0.10 * width) & (lengths <= 0.18 * width)
        horizontal = [(int(xs[start]) + left, int(xs[end]) + left, int(ys[start]) + top)
                      for start, end in zip(starts[accepted], ends[accepted])]
    groups = []
    for x0, x1, y in horizontal:
        group = next((group for group in groups
                      if abs(group[0][0] - x0) <= 3 and abs(group[0][1] - x1) <= 3), None)
        if group is None:
            groups.append([(x0, x1, y)])
        else:
            group.append((x0, x1, y))
    rectangles = []
    for group in groups:
        upper, lower = min(group, key=lambda line: line[2]), max(group, key=lambda line: line[2])
        x0, x1, y0, y1 = upper[0], upper[1], upper[2], lower[2]
        if not 0.13 * height <= y1 - y0 <= 0.20 * height:
            continue
        # 四边须实际存在，拒绝只有两个水平线、文字或不完整卡框。
        if any(np.count_nonzero(np.any(
                gold[y0 - top:y1 - top + 1, max(left, edge - 2) - left:min(right, edge + 3) - left], axis=1))
                / (y1 - y0 + 1) < 0.90 for edge in (x0, x1)):
            continue
        rectangles.append((x0 / width, y0 / height, x1 / width, y1 / height))
    rectangles.sort()
    return tuple(rectangles)
