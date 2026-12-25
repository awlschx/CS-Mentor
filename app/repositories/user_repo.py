import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.knowledge import KnowledgeNode
from app.models.mastery import UserKnowledgeMastery
from app.models.user import LearnerProfile, User
from app.schemas.profile import SubjectMasteryStat


class UserRepository:
    """用户、学习画像与掌握度统计数据访问层."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        stmt = select(User).options(selectinload(User.profile)).where(User.id == user_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        stmt = (
            select(User)
            .options(selectinload(User.profile))
            .where(func.lower(User.email) == email.lower().strip())
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_username(self, username: str) -> User | None:
        stmt = (
            select(User)
            .options(selectinload(User.profile))
            .where(User.username == username.strip())
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_account(self, account: str) -> User | None:
        cleaned = account.strip()
        stmt = (
            select(User)
            .options(selectinload(User.profile))
            .where(
                or_(
                    func.lower(User.email) == cleaned.lower(),
                    User.username == cleaned,
                )
            )
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_user_with_profile(
        self,
        email: str,
        username: str,
        hashed_password: str,
        target_role: str | None = None,
    ) -> User:
        user = User(
            email=email.lower().strip(),
            username=username.strip(),
            hashed_password=hashed_password,
            is_active=True,
        )
        self.session.add(user)
        await self.session.flush()

        profile = LearnerProfile(
            user_id=user.id,
            target_role=target_role or "Agent / 大模型应用开发工程师",
        )
        self.session.add(profile)
        await self.session.commit()

        refreshed = await self.get_by_id(user.id)
        assert refreshed is not None
        return refreshed

    async def get_or_create_profile(self, user_id: uuid.UUID) -> LearnerProfile:
        stmt = select(LearnerProfile).where(LearnerProfile.user_id == user_id)
        result = await self.session.execute(stmt)
        profile = result.scalar_one_or_none()
        if profile is None:
            profile = LearnerProfile(user_id=user_id)
            self.session.add(profile)
            await self.session.commit()
            await self.session.refresh(profile)
        return profile

    async def update_profile(
        self,
        profile: LearnerProfile,
        updates: dict[str, Any],
    ) -> LearnerProfile:
        for field, value in updates.items():
            setattr(profile, field, value)
        await self.session.commit()
        await self.session.refresh(profile)
        return profile

    async def get_mastery_stats(
        self,
        user_id: uuid.UUID,
    ) -> tuple[int, int, list[SubjectMasteryStat]]:
        stmt = (
            select(
                KnowledgeNode.subject,
                func.count(KnowledgeNode.id).label("total_nodes"),
                func.count(UserKnowledgeMastery.id).label("practiced_nodes"),
                func.coalesce(func.avg(UserKnowledgeMastery.mastery_score), 0.0).label(
                    "avg_mastery"
                ),
            )
            .outerjoin(
                UserKnowledgeMastery,
                (UserKnowledgeMastery.knowledge_node_id == KnowledgeNode.id)
                & (UserKnowledgeMastery.user_id == user_id),
            )
            .group_by(KnowledgeNode.subject)
            .order_by(KnowledgeNode.subject)
        )
        rows = (await self.session.execute(stmt)).all()
        total_nodes = 0
        practiced_nodes = 0
        stats: list[SubjectMasteryStat] = []
        for row in rows:
            t_cnt = int(row.total_nodes or 0)
            p_cnt = int(row.practiced_nodes or 0)
            total_nodes += t_cnt
            practiced_nodes += p_cnt
            stats.append(
                SubjectMasteryStat(
                    subject=row.subject,
                    total_nodes=t_cnt,
                    practiced_nodes=p_cnt,
                    avg_mastery=round(float(row.avg_mastery or 0.0), 4),
                )
            )
        return total_nodes, practiced_nodes, stats
