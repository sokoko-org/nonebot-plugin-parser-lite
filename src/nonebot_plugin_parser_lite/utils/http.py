from functools import cache
import ssl

import certifi


@cache
def ssl_context() -> ssl.SSLContext:
    # 直连和代理 transport 共用 certifi 证书，避免重复加载。
    return ssl.create_default_context(cafile=certifi.where())


@cache
def http2_ssl_context() -> ssl.SSLContext:
    # httpcore 会设置 ALPN，HTTP/2 客户端使用独立的上下文。
    return ssl.create_default_context(cafile=certifi.where())
