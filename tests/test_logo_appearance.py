from PIL import Image
from crawl import logos
from crawl.project import Project, prepare
from crawl.render import render_preview
from crawl.export import needs_colour
from crawl.ui.logo_layers import prepare as layer, key
from crawl.ui.widgets import LogoBar


def test_solid_color_preserves_transparency_and_opaque_background():
    transparent = Image.new('RGBA', (3, 1), (0, 0, 0, 0))
    transparent.putpixel((1, 0), (0, 0, 0, 128))
    result = logos.apply_color(transparent, 'solid', (1, 0, 0))
    assert result.getpixel((1, 0)) == (255, 0, 0, 128)
    assert result.getpixel((0, 0))[3] == 0
    opaque = Image.new('RGBA', (3, 1), (0, 0, 0, 255))
    opaque.putpixel((1, 0), (255, 255, 255, 255))
    result = logos.apply_color(opaque, 'solid', (1, 0, 0))
    assert result.getpixel((0, 0)) == (0, 0, 0, 255)
    assert result.getpixel((1, 0)) == (255, 0, 0, 255)


def test_solid_color_roundtrip_render_and_cache(tmp_path):
    image = Image.new('RGBA', (100, 100), (0, 0, 0, 0))
    image.paste((0, 0, 0, 255), (20, 20, 80, 80))
    path = tmp_path / 'logo.png'; image.save(path)
    p = Project(rows=[['[Logo: Example]', '', '']], logos={'Example': str(path)},
                logo_settings={'Example': {'mode': 'solid', 'color': [1, 0, 0]}})
    p.timing.mode = 'manual'
    saved = tmp_path / 'test.crawl.json'; p.save(str(saved)); p = Project.load(str(saved))
    build = prepare(p); item = build.layout.logos[0]
    assert item.color == (1, 0, 0) and item.mode == 'solid'
    assert needs_colour(p.look, build.layout)
    preview = render_preview(build.layout, p.look, 0.25)
    pixel = preview.getpixel((round((item.x + item.w / 2) * .25), round((item.y + item.h / 2) * .25)))
    assert pixel == (255, 0, 0)
    display = layer(item, .25)
    assert display.pixelColor(display.width() // 2, display.height() // 2).red() == 255
    previous = key(item, .25); item.color = (0, 1, 0)
    assert key(item, .25) != previous


def test_appearance_sliders_sync_and_reset_preserves_geometry(qt_application_lifetime):
    bar = LogoBar(); events = []; bar.changed.connect(lambda label, cfg: events.append(cfg))
    bar.load('Example', {'dx': 45, 'dy': 22, 'scale': 1.5, 'black': 12, 'white': 76})
    assert bar.clean.value() == 12 and bar.brighten.value() == 24
    bar.clean.setValue(20); bar.brighten.setValue(30)
    assert events[-1]['black'] == 20 and events[-1]['white'] == 70
    bar.mode.setCurrentIndex(2); assert bar.color.isEnabled()
    bar.reset.click()
    assert events[-1]['black'] == 0 and events[-1]['white'] == 100
    assert events[-1]['mode'] == 'original'
    assert (events[-1]['dx'], events[-1]['dy'], events[-1]['scale']) == (45, 22, 1.5)
    assert not bar.color.isEnabled()
