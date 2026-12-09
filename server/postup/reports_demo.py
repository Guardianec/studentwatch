from datetime import date
from uuid import UUID

from django.utils import timezone

from .models import Achievement, AchievementShare, Membership, StudyGroup, User
from .ranking_demo import seed_ranking


def seed_reports(password):
    demo = seed_ranking(password)
    teacher = User.objects.create_user("demo-print", password=password, role=User.Role.TEACHER, full_name="Олена Друкар")
    group = StudyGroup.objects.create(owner=teacher, name="Багатосторінкова відомість", year=2026)
    pupils = User.objects.bulk_create([User(username=f"print-{i:02d}", full_name=f"Демо учасник {i:02d}", password="!")
                                     for i in range(1, 41)])
    members = Membership.objects.bulk_create([Membership(group=group, student=pupil, status=Membership.Status.APPROVED)
                                               for pupil in pupils])
    source = demo["records"]["final"]
    now = timezone.now()
    results = Achievement.objects.bulk_create([
        Achievement(id=UUID(int=1000 + i, version=4), owner=pupil, competition=source.competition, cycle=source.cycle,
                    stage=source.stage, academic_year=2026, starts_on=date(2026, 11, i % 27 + 1), award="Диплом II ступеня",
                    status=Achievement.Status.SUBMITTED, version=1, submission_count=1, result_kind=Achievement.Result.AWARD)
        for i, pupil in enumerate(pupils, 1)
    ])
    AchievementShare.objects.bulk_create([AchievementShare(achievement=result, membership=member, submitted_at=now)
                                          for result, member in zip(results, members)])
