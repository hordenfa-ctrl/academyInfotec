from PIL import Image, ImageDraw, ImageFont
import os

os.makedirs('static/icons', exist_ok=True)

def make_icon(size, path):
    img = Image.new('RGB', (size, size), '#1e3a8a')
    d = ImageDraw.Draw(img)
    # círculo decorativo
    d.ellipse((size*0.1, size*0.1, size*0.9, size*0.9),
              outline='#ffffff', width=max(2, size // 40))
    # emoji 🎓 desenhado como texto
    try:
        font = ImageFont.truetype('arial.ttf', int(size * 0.5))
    except OSError:
        font = ImageFont.load_default()
    text = '🎓'
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((size - tw) / 2, (size - th) / 2), text, font=font, fill='white')
    img.save(path)

make_icon(192, 'static/icons/icon-192.png')
make_icon(512, 'static/icons/icon-512.png')
print('Ícones criados em static/icons/')
