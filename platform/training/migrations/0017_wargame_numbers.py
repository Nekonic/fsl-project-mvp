from django.db import migrations

RENAMED = {"board": "w1", "corp": "w2"}
DOMAIN = "range.fsl.aps.or.kr"
FORMER_DOMAIN = "fsl.aps.or.kr"
DEFENCE = "/etc/nginx/defence"
SERVER_FILE = f"{DEFENCE}/server.conf"
COPIED = ("title", "image", "objective_model", "case_file", "default_traffic")


def site_file(app):
    return f"{DEFENCE}/{app}.conf"


def files_moved(files, app):
    if not isinstance(files, dict):
        return files
    moved = {path: text for path, text in files.items() if path not in {site_file(one) for one in RENAMED}}
    if site_file(app) in files:
        moved[SERVER_FILE] = files[site_file(app)]
    return moved


def files_moved_back(files, app):
    if not isinstance(files, dict) or SERVER_FILE not in files:
        return files
    moved = {path: text for path, text in files.items() if path != SERVER_FILE}
    moved[site_file(app)] = files[SERVER_FILE]
    return moved


def posture_moved(document, move):
    if isinstance(document, dict) and isinstance(document.get("waf_files"), dict):
        return {**document, "waf_files": move(document["waf_files"])}
    return document


def snapshot_moved(snapshot, wargame, app, forward, move):
    if not isinstance(snapshot, dict):
        return snapshot
    moved = dict(snapshot)
    if isinstance(moved.get("wargame"), dict):
        named = {key: value for key, value in moved["wargame"].items() if key != "app"}
        moved["wargame"] = {**named, "id": wargame, **({"app": app} if forward else {})}
    if "start_posture" in moved:
        moved["start_posture"] = posture_moved(moved["start_posture"], move)
    if isinstance(moved.get("round"), dict) and "posture" in moved["round"]:
        moved["round"] = {**moved["round"], "posture": posture_moved(moved["round"]["posture"], move)}
    return moved


def renumbered(apps, forward):
    Wargame = apps.get_model("training", "Wargame")
    Posture = apps.get_model("training", "Posture")
    Problem = apps.get_model("training", "Problem")
    Allocation = apps.get_model("training", "Allocation")
    Round = apps.get_model("training", "Round")
    RoundRecord = apps.get_model("training", "RoundRecord")
    RuleSet = apps.get_model("training", "RuleSet")
    RuleTest = apps.get_model("training", "RuleTest")
    for app, number in RENAMED.items():
        old, new = (app, number) if forward else (number, app)
        held = Wargame.objects.filter(id=old).first()
        if held is None:
            continue
        host = f"{number}.{DOMAIN}" if forward else f"{app}.{FORMER_DOMAIN}"
        Wargame.objects.update_or_create(id=new, defaults={
            **{name: getattr(held, name) for name in COPIED}, "hosts": [host], "public_url": f"http://{host}"})

        def move(files, app=app):
            return files_moved(files, app) if forward else files_moved_back(files, app)

        for model in (Posture, Problem, Allocation, RoundRecord):
            model.objects.filter(wargame_id=old).update(wargame_id=new)
        for posture in Posture.objects.filter(wargame_id=new):
            posture.waf_files = move(posture.waf_files)
            posture.save(update_fields=["waf_files"])
        rounds = Round.objects.filter(allocation__wargame_id=new)
        for one in rounds:
            one.snapshot = snapshot_moved(one.snapshot, new, app, forward, move)
            one.save(update_fields=["snapshot"])
        for model in (RuleSet, RuleTest):
            for kept in model.objects.filter(round__in=rounds):
                kept.files = move(kept.files)
                kept.save(update_fields=["files"])
        Wargame.objects.filter(id=old).delete()


def forwards(apps, schema_editor):
    renumbered(apps, True)


def backwards(apps, schema_editor):
    renumbered(apps, False)


class Migration(migrations.Migration):

    dependencies = [
        ("training", "0016_mistake_kinds_and_fields_removed"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
