# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Images a customer may have, as ``image_1920`` stores them."""
import base64
import io
import random

from PIL import Image

# Odoo stores these two as they come.
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
WEBP = b'RIFF\x1a\x00\x00\x00WEBPVP8X' + bytes(18)


def picture(image_format='PNG', size=(40, 20), mode='RGB', noise=False, **options):
    """The bytes of an image; one of ``noise`` does not compress, so only fewer pixels make it smaller."""
    if noise:
        bands = len(Image.new(mode, (1, 1)).getbands())
        image = Image.frombytes(mode, size, random.Random(7).randbytes(size[0] * size[1] * bands))
    else:
        image = Image.new(mode, size, 'red' if mode in ('RGB', 'RGBA') else 1)
    stream = io.BytesIO()
    image.save(stream, format=image_format, **options)
    return stream.getvalue()


def stored(content):
    return base64.b64encode(content)


def damage(partner):
    """Leave of every stored size of the image of ``partner`` its first bytes alone: the type still shows, nothing can be decoded."""
    partner.env.flush_all()
    files = partner.env['ir.attachment'].search([
        ('res_model', '=', 'res.partner'), ('res_id', '=', partner.id), ('res_field', 'like', 'image_%'),
    ])
    for file in files:
        file.raw = file.raw[:20]
    partner.env.invalidate_all()


def opened(content):
    """The decoded image of ``content``."""
    image = Image.open(io.BytesIO(content))
    image.load()
    return image
