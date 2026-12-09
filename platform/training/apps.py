from django.apps import AppConfig


class TrainingConfig(AppConfig):
    name = "training"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from sandbox import targets
        from training.content import wargames

        targets.provide(wargames.targets)
