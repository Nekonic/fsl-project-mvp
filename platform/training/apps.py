from django.apps import AppConfig


class TrainingConfig(AppConfig):
    name = "training"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from sandbox import service, targets
        from training.content import wargames
        from training.round import lifecycle
        from users import vpn

        targets.provide(wargames.targets)
        service.count_by(wargames.ready_counts)
        vpn.attach_by(lifecycle.attach_issued_tunnel)
