from dataclasses import replace
from PIL import Image, ImageChops
from crawl.look import Look
from crawl.layout import Layout, Line, LogoItem
from crawl.render import render_preview
from crawl.ui.preview_cache import render_cached


def test_preview_tiles_match_full_render_and_invalidate(tmp_path):
    path = tmp_path / 'logo.png'
    Image.new('RGBA',(120,80),(210,150,80,200)).save(path)
    look = Look()
    L = Layout(look.width,6000, lines=[Line('Boundary text','name',500,2048,'ls')],
               logos=[LogoItem('A',str(path),100,4000,300,200)], target_height=6000)
    first, cache = render_cached(L,look,.25)
    assert ImageChops.difference(first,render_preview(L,look,.25).convert('RGB')).getbbox() is None
    L.logos[0] = replace(L.logos[0],x=170)
    moved, next_cache = render_cached(L,look,.25,cache)
    assert any(key != 'artwork' and key in cache and value is cache[key] for key,value in next_cache.items())
    assert ImageChops.difference(moved,render_preview(L,look,.25).convert('RGB')).getbbox() is None
    assert ImageChops.difference(first,moved).getbbox() is not None
    Image.new('RGBA',(120,80),(255,255,255,255)).save(path)
    changed, _ = render_cached(L,look,.25,next_cache)
    assert ImageChops.difference(changed,render_preview(L,look,.25).convert('RGB')).getbbox() is None
    assert ImageChops.difference(moved,changed).getbbox() is not None


def test_fractional_preview_sizes_match_full_render():
    look = Look()
    look.width = 4096
    for height in (6000,6016):
        L=Layout(4096,height,lines=[Line('Fractional boundary','name',400,2048,'ls')],target_height=height)
        image,_=render_cached(L,look,960/4096)
        assert ImageChops.difference(image,render_preview(L,look,960/4096).convert('RGB')).getbbox() is None
