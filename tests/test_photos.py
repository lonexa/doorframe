import io

import pytest
from PIL import Image

from doorframe.photos import SCREEN, PhotoReel, find, prepare


@pytest.fixture
def folder(tmp_path):
    for n in range(4):
        Image.new("RGB", (400, 300), (60 * n, 0, 0)).save(tmp_path / f"{n}.jpg")
    return tmp_path


def test_finding_photos_skips_thumbnails_and_other_files(folder):
    for name in ("@eaDir/a.jpg", ".thumbs/b.jpg", "trip/c.PNG", "notes.txt", ".hidden.jpg"):
        path = folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"")
    assert sorted(p.name for p in find(folder)) == ["0.jpg", "1.jpg", "2.jpg", "3.jpg", "c.PNG"]


def test_photos_are_turned_shrunk_filled_and_dated(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6   # stored on its side
    exif.get_ifd(0x8769)[36867] = "2024:07:09 10:00:00"
    Image.new("RGB", (4000, 3000), (0, 200, 0)).save(tmp_path / "a.jpg", exif=exif)
    jpeg, caption = prepare(tmp_path / "a.jpg")
    image = Image.open(io.BytesIO(jpeg))
    assert image.size == SCREEN and caption == "July 2024"
    assert image.getpixel((960, 540))[1] > 180 > 120 > image.getpixel((50, 540))[1]
    plain, _ = prepare(tmp_path / "a.jpg", fill=False)
    assert Image.open(io.BytesIO(plain)).size == (810, 1080)
    assert not Image.open(io.BytesIO(jpeg)).getexif()   # where it was taken isn't passed on


def test_every_photo_comes_up_once_before_any_repeats(folder):
    reel = PhotoReel(str(folder))
    assert reel.scan() == 4
    for _ in range(3):
        assert len({reel._draw() for _ in range(4)}) == 4


def test_new_photos_join_and_deleted_ones_go(folder):
    reel = PhotoReel(str(folder))
    reel.scan()
    first = reel._draw()
    Image.new("RGB", (10, 10)).save(folder / "new.jpg")
    gone = next(p for p in reel.paths if p != first)
    gone.unlink()
    reel.scan()
    rest = {reel._draw() for _ in range(3)}
    assert folder / "new.jpg" in rest and gone not in rest and first not in rest


def test_a_damaged_photo_is_skipped(folder):
    for path in find(folder):
        path.write_bytes(b"not a photo")
    reel = PhotoReel(str(folder))
    reel.scan()
    assert not reel.prepare_one() and reel.next() is None


def test_when_photos_are_not_ready_an_earlier_one_shows_again(folder):
    reel = PhotoReel(str(folder))
    reel.scan()
    reel.prepare_one()
    photo = reel.next()
    assert reel.next() == photo and reel.get(photo.id) == photo and reel.get("nope") is None
