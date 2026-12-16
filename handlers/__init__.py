from .user import user_router
from .admin import admin_router
from .teacher import teacher_router
from .registration import registration_router
from .broadcast import broadcast_router

__all__ = ["user_router", "admin_router", "teacher_router", "registration_router", "broadcast_router"]
