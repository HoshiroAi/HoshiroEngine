# SPDX-License-Identifier: Apache-2.0
"""Подготовка одного изображения. По сети ничего не загружается."""
import base64
import binascii
from dataclasses import dataclass
import io


@dataclass
class Picture:
    w: int
    h: int
    data: bytes

    def insert(self, family, ids):
        marker = dict(qwen4=248056, qwen38=248056, glimmer=200090, inkling=200054)[family]
        if ids.count(marker) != 1:
            raise ValueError('Ожидался один маркер изображения')
        begin = ids.index(marker)
        count = self.w*self.h//4
        ids[begin:begin+1] = [marker]*count
        return f'V {begin} {self.w} {self.h} ' + self.data.hex()


def picture(request, profile):
    items = [p for msg in request.get('messages', []) if isinstance(msg.get('content'), list)
             for p in msg['content'] if p.get('type') in ('image', 'image_url', 'input_image')]
    if not items:
        return None
    if not profile.vision:
        raise ValueError('Запустите профиль с параметром --vision для изображений')
    if len(items) != 1:
        raise ValueError('Поддерживается одно изображение за запрос')
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ValueError('Нужен Pillow. Выполните ./hoshiro setup --vision') from exc
    url = items[0].get('image_url',items[0].get('image'))
    if isinstance(url, dict):
        url = url.get('url')
    if not isinstance(url,str) or url.partition(',')[0].lower() not in {
            'data:image/png;base64', 'data:image/jpeg;base64', 'data:image/webp;base64'}:
        raise ValueError('Передайте локальную картинку в виде data URL (PNG, JPEG или WebP)')
    try:
        raw = base64.b64decode(url.partition(',')[2],validate=True)
        with Image.open(io.BytesIO(raw),formats=('PNG','JPEG','WEBP')) as src:
            if src.width*src.height > 16_777_216:
                raise ValueError('Разрешение входного изображения ограничено 16 Мп')
            src = ImageOps.exif_transpose(src).convert('RGB')
            patch = dict(qwen4=16,qwen38=16,inkling=20,glimmer=14)[profile.family]
            limit = profile.grid
            size = max(src.width,src.height)
            def extent(px):
                return 2*max(1,round(limit*px/(2*size)))
            w,h = extent(src.width),extent(src.height)
            rgb = src.resize((w*patch,h*patch),Image.Resampling.LANCZOS)
            return Picture(w,h,rgb.tobytes())
    except (OSError,binascii.Error,Image.DecompressionBombError) as exc:
        raise ValueError('Не удалось декодировать изображение') from exc
