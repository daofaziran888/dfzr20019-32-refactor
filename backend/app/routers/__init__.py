"""业务路由汇总：质检授权与交接路由先注册，通用资源路由后注册。

``/api/qc/*`` 是具体路径，必须先于通用的 ``/api/{module}`` 动态路由注册，
否则 ``qc`` 可能被当作模块 key 分派。
"""
from app.routers import qc, resource

ROUTERS = [qc, resource]
