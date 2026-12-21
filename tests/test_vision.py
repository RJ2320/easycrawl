import base64
from io import BytesIO

from PIL import Image

from crawl import assistant_tools, local_model, project, vision


def test_complete_vision_pair_and_text_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(local_model, "MODEL", tmp_path / local_model.MODEL_NAME)
    monkeypatch.setattr(local_model, "SERVER", tmp_path / "server")
    local_model.SERVER.touch()
    monkeypatch.setattr(local_model, "VISION_ENABLED", True)
    for key in ("VL_SIZE", "PROJECTOR_SIZE", "SIZE"):
        monkeypatch.setattr(local_model, key, 1)
    local_model.MODEL.write_bytes(b"a")
    (tmp_path / local_model.VL_NAME).write_bytes(b"b")
    assert local_model.ready() and not local_model.vision_enabled()
    (tmp_path / local_model.PROJECTOR).write_bytes(b"c")
    assert local_model.ready() and local_model.vision_enabled()
    monkeypatch.setattr(local_model, "VISION_ENABLED", False)
    assert local_model.ready() and not local_model.vision_enabled()


def test_reference_is_in_memory_and_bounded(tmp_path):
    path = tmp_path / "example.png"
    Image.new("RGBA", (2048, 1024), "white").save(path)
    data = vision.reference(path)["image_url"]["url"]
    assert data.startswith("data:image/png;base64,")
    with Image.open(BytesIO(base64.b64decode(data.split(",")[1]))) as decoded:
        assert decoded.size == (1536, 768)


def test_visual_and_text_messages():
    p = project.Project(rows=[["Editor", "", "Avery"]])
    desk = assistant_tools.Desk(p, live={"preview":{"available":True, "frame":0}})
    desk.vision = True
    frame, facts = vision.frame_part(desk, 1)
    assert frame["type"] == "image_url"
    assert "right-aligned" in facts["text"] and "left-aligned" in facts["text"]
    assert "Avery" in facts["text"]
    requests = []

    class Model:
        def ask(self, messages, cancelled, structured):
            requests.append(messages[-1]["content"])
            if len(requests) == 1:
                return '{"tool":"frame"}'
            return '{"answer":"ok"}'

    def ask(question):
        return desk.converse(Model(), question, [], "", lambda text:None, lambda:False)

    assert ask("What do you think of this?").calls == ["current frame"]
    assert isinstance(requests[0], str)
    assert requests[1][0]["type"] == "image_url"
    ask("What is my frame rate?")
    assert isinstance(requests[2], str)
    desk.include_frame = True
    ask("And this?")
    assert requests[3][0]["type"] == "image_url"


def test_frame_cache_tracks_playhead_and_rebuild(monkeypatch):
    from crawl import render
    calls = []
    def still(*args):
        calls.append(args[2])
        return Image.new("RGB", (64, 64))
    monkeypatch.setattr(render, "render_still", still)
    p = project.Project(rows=[["Editor", "", "Avery"]])
    live = {"preview": {"available":True, "frame":5}}
    first = assistant_tools.Desk(p, live=live)
    second = assistant_tools.Desk(p, live=live)
    second.build = first.build
    assert vision.frame_part(first) is vision.frame_part(second)
    live["preview"]["frame"] = 6
    vision.frame_part(second)
    p.rows[0][2] = "Alex"
    vision.frame_part(assistant_tools.Desk(p, live=live))
    assert calls == [5,6,6]
