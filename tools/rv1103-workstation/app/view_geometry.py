"""Display-only mirror/quarter-turn mappings; native data and calibration stay unchanged."""
def rotated_shape(rows, cols, degrees):
    return (cols, rows) if degrees in (90, 270) else (rows, cols)


def native_to_view(row, col, rows, cols, degrees, mirror_horizontal=False):
    if mirror_horizontal:
        col = cols-1-col
    if degrees == 90: return col, rows-1-row
    if degrees == 180: return rows-1-row, cols-1-col
    if degrees == 270: return cols-1-col, row
    return row, col


def view_to_native(row, col, rows, cols, degrees, mirror_horizontal=False):
    if degrees == 90: row, col = rows-1-col, row
    elif degrees == 180: row, col = rows-1-row, cols-1-col
    elif degrees == 270: row, col = col, cols-1-row
    if mirror_horizontal:
        col = cols-1-col
    return row, col


def rotate_image(image, degrees, mirror_horizontal=False):
    from PIL import Image
    if mirror_horizontal:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    operation = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                 270: Image.Transpose.ROTATE_90}.get(degrees)
    return image.transpose(operation) if operation is not None else image


def rgb_size(width, height, degrees, mode, available):
    height, width = rotated_shape(height, width, degrees)
    if mode == "适应窗口":
        ratio = min(max(1, available[0])/width, max(1, available[1])/height)
    else:
        ratio = {"1:2": 0.5, "1:1": 1, "2:1": 2}[mode]
    return max(1, round(width*ratio)), max(1, round(height*ratio))
