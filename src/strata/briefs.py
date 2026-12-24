"""Only the selected role and the current task cross the dispatch boundary."""


def goal(case, changes):
    width, height = case["size"]
    return f"{width}x{height} px. " + "\n".join([case["goal"], *changes])


def templates(*, scratch=False):
    start = ("Construct all geometry in code from scratch. Do not import models."
             if scratch else "Use the supplied {asset} as the starting asset.")
    check = ("original geometry built in code without imported models"
             if scratch else "use of the supplied asset")
    author = """Create one polished, full-resolution 3D character still in Blender. Work independently on the art until delivery. Hard stop {deadline}. Leave time to render and verify.
Visual brief:
{goal}

""" + start + """ Use ref/ as visual references only. Build a genuine editable 3D scene, with no reference-image overlays or painted post-render fixes. Build the eyes as independent 3D geometry rather than face-surface patches, with convex eye volume and clean lid wrap across front, 3/4, and profile. Use only local assets, no network, external services or delegates.
Read tools/README.md. Always use bash tools/blender.sh for Blender (shared lock). Use CUDA only if the device check succeeds. For Python use uv run python (Pillow and NumPy installed).
Deliver scene.blend with active camera and packed or relative resources, plus its full-size 8-bit RGB/RGBA render.png. Make it reproducible from a clean input copy with bash tools/blender.sh run src/build.py followed by bash tools/blender.sh render scene.blend render.png. Only src/*.py and src/*.json (including subfolders) travel with the scene. Keep study scripts in studies/ for local reuse outside the delivery. Keep the first render in studies/. Briefly narrate visible issues, changes and checks. Report what you verified and any limitations in Chinese.
If present, read HANDOFF.md as prior author notes. Update or remove it at delivery. Only the next author receives this optional file.
{handoff}"""

    task = {
        "visual": """Independently review A.png against the visual brief and ref/. View the full original. Compare structure at a common scale where appropriate. Judge the overall read, volume, overlaps and weight of major shapes as well as detail. Identify strengths worth preserving.""",
        "compare": """Independently compare A.png and B.png against the visual brief and ref/. View both full originals. The labels are random. Describe gains and losses in both directions in the summary. For each relative loss cite only the file that is worse. Exclude shared flaws. Do not infer chronology.""",
        "engineering": """Independently audit scene.blend, src/build.py and render.png. Verify """ + check + """, genuine editable 3D construction, dependencies, camera, reproducibility and relevant evaluated geometry. Review geometry.json, the independent scene re-render proof.png, the clean source rebuild rebuilt.png and their measured differences in comparison.json. Distinguish intentional overlaps, open patches and outline shells from defects. Use bash tools/blender.sh for every Blender call (shared lock). Leave supplied files unchanged. Summarize concrete results including any pixel differences.""",
    }
    files = {"visual": "A.png and the reference image paths used",
             "compare": "A.png, B.png and the reference image paths used",
             "engineering": "scene.blend, src/build.py, render.png, geometry.json, proof.png, rebuilt.png and comparison.json"}
    review = """{task}
Visual brief:
{goal}

Use only the supplied materials. No network or delegates. Scratch space: /tmp. Use uv run python for Python (Pillow and NumPy available). Hard stop {deadline}.
Report in Chinese. In inspected list exact relative paths you checked, including {files}. For each finding name the affected file, exact location, observable impact and evidence. P0 breaks the core result, P1 materially harms it, P2 is minor. Record strengths in keep. Mark evidence incomplete if essential checks are missing and list them in gaps. Otherwise use sufficient and an empty gaps array."""
    return {"author": author, "review": review, "task": task, "files": files}


def create(case, changes, handoff, deadline):
    return case["templates"]["author"].format(
        goal=goal(case, changes), asset=case["asset"], deadline=deadline, handoff=handoff
    ).strip()


def author_prompt(case, task, deadline):
    handoff = task["handoff"]
    if "author_note" in task:
        handoff += "\n\nPrivate feedback for this revision only:\n" + task["author_note"]
    return create(case, task["changes"], handoff, deadline)


def review(role, case, changes, deadline):
    frozen = case["templates"]
    return frozen["review"].format(
        task=frozen["task"][role], files=frozen["files"][role],
        goal=goal(case, changes), deadline=deadline,
    )
