import subprocess

import pytest
from PIL import Image

from inbox_automation import InboxError, Post
from instagram_automation import posting
from instagram_automation.inbox import NETWORK


def post(folder, *names, kind=None):
    media = tuple(folder / name for name in names)
    return Post(kind=kind or ("photo" if len(names) == 1 else "carousel"), text="", media=media, audience="public", ai_generated=False, folder=folder)


def refused(what):
    with pytest.raises(InboxError) as caught:
        posting.check(what)
    assert caught.value.exit_code == 2
    return caught.value.code


def test_the_network_offers_posts():
    assert [(kind.id, kind.files) for kind in NETWORK.publishing.kinds] == [("photo", (1, 1)), ("carousel", (2, 10)), ("video", (1, 1))]
    assert NETWORK.publishing.audiences == ("public",) and NETWORK.publishing.ai_label and NETWORK.publishing.max_text == 2200


def test_photos_instagram_would_cut_are_refused(tmp_path):
    for name, size in {"square.png": (600, 600), "large.jpg": (1200, 1200), "nearly.jpg": (611, 600), "tallest.jpg": (900, 1200), "widest.jpg": (1146, 600), "tall.jpg": (800, 1200), "wide.jpg": (1300, 600)}.items():
        Image.new("RGB", size).save(tmp_path / name)
    turned = Image.Exif()
    turned[0x0112] = 6  # a phone's photo: stored lying down, shown upright
    Image.new("RGB", (1200, 900)).save(tmp_path / "phone.jpg", exif=turned)
    (tmp_path / "text.jpg").write_text("not a photo")

    for name in ("square.png", "tallest.jpg", "widest.jpg", "phone.jpg"):
        posting.check(post(tmp_path, name))
    posting.check(post(tmp_path, "tallest.jpg", "phone.jpg"))
    posting.check(post(tmp_path, "square.png", "large.jpg"))
    for names in (("tall.jpg",), ("wide.jpg",), ("text.jpg",), ("square.png", "tallest.jpg"), ("square.png", "nearly.jpg")):
        assert refused(post(tmp_path, *names)) == "INVALID_MEDIA"


def test_only_an_mp4_with_h264_passes(tmp_path):
    def video(name, codec):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x48:r=5", "-t", "1", "-c:v", codec, "-pix_fmt", "yuv420p",
                        tmp_path / name], check=True)
        return post(tmp_path, name, kind="video")

    try:
        good, other = video("good.mp4", "libx264"), video("other.mp4", "mpeg4")
    except FileNotFoundError:
        pytest.skip("needs ffmpeg")
    posting.check(good)
    assert refused(other) == "INVALID_MEDIA"
