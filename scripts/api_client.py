#!/usr/bin/env python3
"""
Typed HTTP Client with auth, retry, caching, and rate limiting.
Production-ready for microservice integration.
"""

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, TypeVar, Union
from urllib.parse import urljoin

import httpx
from pydantic import BaseModel, ValidationError
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


@dataclass
class CacheEntry:
    """Cache entry with timestamp and ETag."""
    data: Any
    timestamp: float
    etag: Optional[str] = None
    expires_at: Optional[float] = None


class APICache:
    """Simple file-based cache with TTL and ETag support."""

    def __init__(self, cache_dir: str = ".api_cache", default_ttl: int = 300):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.default_ttl = default_ttl
        self._memory_cache: Dict[str, CacheEntry] = {}

    def _get_key(self, method: str, url: str, params: Optional[Dict] = None, json_data: Optional[Dict] = None) -> str:
        """Generate cache key from request."""
        key_data = f"{method}:{url}:{json.dumps(params, sort_keys=True)}:{json.dumps(json_data, sort_keys=True)}"
        return hashlib.sha256(key_data.encode()).hexdigest()[:32]

    def get(self, key: str) -> Optional[CacheEntry]:
        """Get cache entry if not expired."""
        # Check memory cache first
        if key in self._memory_cache:
            entry = self._memory_cache[key]
            if entry.expires_at is None or entry.expires_at > time.time():
                return entry
            else:
                del self._memory_cache[key]

        # Check file cache
        cache_file = self.cache_dir / f"{key}.json"
        if cache_file.exists():
            try:
                data = json.loads(cache_file.read_text())
                entry = CacheEntry(**data)
                if entry.expires_at is None or entry.expires_at > time.time():
                    self._memory_cache[key] = entry
                    return entry
                else:
                    cache_file.unlink()
            except Exception:
                pass
        return None

    def set(self, key: str, data: Any, ttl: Optional[int] = None, etag: Optional[str] = None):
        """Set cache entry."""
        ttl = ttl or self.default_ttl
        entry = CacheEntry(
            data=data,
            timestamp=time.time(),
            etag=etag,
            expires_at=time.time() + ttl if ttl > 0 else None,
        )
        self._memory_cache[key] = entry

        # Persist to file
        cache_file = self.cache_dir / f"{key}.json"
        cache_file.write_text(json.dumps({
            "data": entry.data,
            "timestamp": entry.timestamp,
            "etag": entry.etag,
            "expires_at": entry.expires_at,
        }))

    def clear(self):
        """Clear all cache."""
        self._memory_cache.clear()
        for f in self.cache_dir.glob("*.json"):
            f.unlink()


@dataclass
class RetryConfig:
    """Configuration for retry behavior."""
    max_attempts: int = 3
    base_delay: float = 1.0
    max_delay: float = 30.0
    exponential_base: float = 2.0
    retry_on_status: List[int] = field(default_factory=lambda: [429, 500, 502, 503, 504])


@dataclass
class RateLimitConfig:
    """Configuration for rate limiting."""
    requests_per_second: float = 10.0
    burst: int = 20


class TokenBucket:
    """Token bucket rate limiter."""

    def __init__(self, rate: float, burst: int):
        self.rate = rate
        self.burst = burst
        self.tokens = float(burst)
        self.last_update = time.monotonic()

    async def acquire(self, tokens: int = 1):
        while True:
            now = time.monotonic()
            elapsed = now - self.last_update
            self.tokens = min(self.burst, self.tokens + elapsed * self.rate)
            if self.tokens >= tokens:
                self.tokens -= tokens
                self.last_update = now
                return
            await asyncio.sleep(0.01)


class AuthBase:
    """Base class for authentication."""

    async def apply(self, request: httpx.Request):
        raise NotImplementedError


class BearerTokenAuth(AuthBase):
    """Bearer token authentication."""

    def __init__(self, token: str):
        self.token = token

    async def apply(self, request: httpx.Request):
        request.headers["Authorization"] = f"Bearer {self.token}"


class APIKeyAuth(AuthBase):
    """API key authentication (header or query param)."""

    def __init__(self, key: str, header: str = "X-API-Key", query_param: Optional[str] = None):
        self.key = key
        self.header = header
        self.query_param = query_param

    async def apply(self, request: httpx.Request):
        if self.query_param:
            # Add to URL query params
            params = dict(request.url.params)
            params[self.query_param] = self.key
            request.url = request.url.copy_with(params=params)
        else:
            request.headers[self.header] = self.key


class BasicAuth(AuthBase):
    """HTTP Basic Authentication."""

    def __init__(self, username: str, password: str):
        self.username = username
        self.password = password

    async def apply(self, request: httpx.Request):
        import base64
        credentials = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        request.headers["Authorization"] = f"Basic {credentials}"


class OAuth2Auth(AuthBase):
    """OAuth2 client credentials flow with automatic token refresh."""

    def __init__(
        self,
        token_url: str,
        client_id: str,
        client_secret: str,
        scopes: Optional[List[str]] = None,
    ):
        self.token_url = token_url
        self.client_id = client_id
        self.client_secret = client_secret
        self.scopes = scopes or []
        self._access_token: Optional[str] = None
        self._expires_at: float = 0

    async def _fetch_token(self) -> str:
        async with httpx.AsyncClient() as client:
            data = {
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }
            if self.scopes:
                data["scope"] = " ".join(self.scopes)

            response = await client.post(self.token_url, data=data)
            response.raise_for_status()
            token_data = response.json()

            self._access_token = token_data["access_token"]
            expires_in = token_data.get("expires_in", 3600)
            self._expires_at = time.time() + expires_in - 60  # Refresh 1 min early
            return self._access_token

    async def apply(self, request: httpx.Request):
        if not self._access_token or time.time() >= self._expires_at:
            await self._fetch_token()
        request.headers["Authorization"] = f"Bearer {self._access_token}"


class APIClient:
    """
    Production-ready HTTP client with:
    - Multiple authentication methods
    - Automatic retry with exponential backoff
    - Request/response caching with ETag support
    - Rate limiting (token bucket)
    - Structured logging
    - Pydantic model validation
    - Request/response hooks
    - Timeout configuration
    """

    def __init__(
        self,
        base_url: str,
        auth: Optional[AuthBase] = None,
        default_headers: Optional[Dict[str, str]] = None,
        timeout: float = 30.0,
        retry_config: Optional[RetryConfig] = None,
        rate_limit: Optional[RateLimitConfig] = None,
        cache: Optional[APICache] = None,
        verify_ssl: bool = True,
        follow_redirects: bool = True,
    ):
        self.base_url = base_url.rstrip("/")
        self.auth = auth
        self.default_headers = default_headers or {}
        self.timeout = timeout
        self.retry_config = retry_config or RetryConfig()
        self.rate_limiter = TokenBucket(rate_limit.requests_per_second, rate_limit.burst) if rate_limit else None
        self.cache = cache
        self.verify_ssl = verify_ssl
        self.follow_redirects = follow_redirects

        # Request/response hooks
        self._request_hooks: List[callable] = []
        self._response_hooks: List[callable] = []

        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        await self._ensure_client()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()

    async def _ensure_client(self):
        if self._client is None:
            limits = httpx.Limits(max_connections=20, max_keepalive_connections=10)
            timeout = httpx.Timeout(self.timeout)
            self._client = httpx.AsyncClient(
                limits=limits,
                timeout=timeout,
                follow_redirects=self.follow_redirects,
                verify=self.verify_ssl,
            )

    async def close(self):
        if self._client:
            await self._client.aclose()
            self._client = None

    def add_request_hook(self, hook: callable):
        """Add a request hook: hook(request) -> request"""
        self._request_hooks.append(hook)

    def add_response_hook(self, hook: callable):
        """Add a response hook: hook(response) -> response"""
        self._response_hooks.append(hook)

    def _build_url(self, path: str) -> str:
        """Build full URL from path."""
        if path.startswith("http"):
            return path
        return urljoin(self.base_url + "/", path.lstrip("/"))

    def _prepare_request(
        self,
        method: str,
        path: str,
        params: Optional[Dict] = None,
        json_data: Optional[Dict] = None,
        data: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
        files: Optional[Dict] = None,
    ) -> httpx.Request:
        """Prepare HTTP request."""
        url = self._build_url(path)
        request_headers = {**self.default_headers, **(headers or {})}

        request = httpx.Request(
            method=method.upper(),
            url=url,
            params=params,
            json=json_data,
            data=data,
            headers=request_headers,
            files=files,
        )

        # Apply auth
        if self.auth:
            # Note: auth.apply is async, but httpx.Request is sync
            # We'll apply auth in the actual request method
            pass

        # Run request hooks
        for hook in self._request_hooks:
            request = hook(request)

        return request

    async def _send_with_retry(self, request: httpx.Request) -> httpx.Response:
        """Send request with retry logic."""
        await self._ensure_client()

        # Apply auth
        if self.auth:
            await self.auth.apply(request)

        # Rate limiting
        if self.rate_limiter:
            await self.rate_limiter.acquire()

        @retry(
            wait=wait_exponential(
                multiplier=self.retry_config.base_delay,
                max=self.retry_config.max_delay,
                exp_base=self.retry_config.exponential_base,
            ),
            stop=stop_after_attempt(self.retry_config.max_attempts),
            retry=retry_if_exception_type((
                httpx.RequestError,
                httpx.TimeoutException,
            )),
            reraise=True,
        )
        async def _do_request():
            response = await self._client.send(request)

            # Check for retryable status codes
            if response.status_code in self.retry_config.retry_on_status:
                raise httpx.HTTPStatusError(
                    f"Status {response.status_code}",
                    request=request,
                    response=response,
                )

            return response

        return await _do_request()

    async def request(
        self,
        method: str,
        path: str,
        params: Optional[Dict] = None,
        json_data: Optional[Dict] = None,
        data: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
        files: Optional[Dict] = None,
        model: Optional[Type[T]] = None,
        cache_ttl: Optional[int] = None,
        use_cache: bool = True,
    ) -> Union[httpx.Response, T, Dict, List]:
        """
        Make HTTP request with all features.

        Args:
            method: HTTP method
            path: API path
            params: Query parameters
            json_data: JSON body
            data: Form/data body
            headers: Additional headers
            files: File uploads
            model: Pydantic model for response validation
            cache_ttl: Cache TTL in seconds (None = use default, 0 = no cache)
            use_cache: Whether to use cache (GET only)
        """
        # Check cache for GET requests
        cache_key = None
        if use_cache and method.upper() == "GET" and self.cache and cache_ttl != 0:
            cache_key = self.cache._get_key(method, self._build_url(path), params, json_data)
            cached = self.cache.get(cache_key)
            if cached:
                logger.debug(f"Cache hit: {path}")
                if model:
                    return model(**cached.data)
                return cached.data

        # Prepare request
        request = self._prepare_request(method, path, params, json_data, data, headers, files)

        # Send with retry
        response = await self._send_with_retry(request)

        # Run response hooks
        for hook in self._response_hooks:
            response = hook(response)

        # Handle response
        response.raise_for_status()

        # Parse JSON response
        try:
            result = response.json()
        except Exception:
            result = response.text

        # Cache successful GET responses
        if cache_key and method.upper() == "GET" and self.cache:
            etag = response.headers.get("ETag")
            self.cache.set(cache_key, result, ttl=cache_ttl, etag=etag)

        # Validate with Pydantic model
        if model:
            try:
                if isinstance(result, list):
                    return [model(**item) for item in result]
                return model(**result)
            except ValidationError as e:
                logger.error(f"Response validation failed: {e}")
                raise

        return result

    # Convenience methods
    async def get(self, path: str, params: Optional[Dict] = None, **kwargs) -> Any:
        return await self.request("GET", path, params=params, **kwargs)

    async def post(self, path: str, json_data: Optional[Dict] = None, **kwargs) -> Any:
        return await self.request("POST", path, json_data=json_data, **kwargs)

    async def put(self, path: str, json_data: Optional[Dict] = None, **kwargs) -> Any:
        return await self.request("PUT", path, json_data=json_data, **kwargs)

    async def patch(self, path: str, json_data: Optional[Dict] = None, **kwargs) -> Any:
        return await self.request("PATCH", path, json_data=json_data, **kwargs)

    async def delete(self, path: str, **kwargs) -> Any:
        return await self.request("DELETE", path, **kwargs)


# Example usage with Pydantic models
class User(BaseModel):
    id: int
    name: str
    email: str
    active: bool = True


class UserList(BaseModel):
    users: List[User]
    total: int
    page: int
    per_page: int


async def example():
    """Example usage."""
    # With bearer token
    async with APIClient(
        base_url="https://api.example.com",
        auth=BearerTokenAuth("your-token"),
        rate_limit=RateLimitConfig(requests_per_second=5, burst=10),
        cache=APICache(default_ttl=60),
    ) as client:
        # Get with caching and validation
        users = await client.get("/users", params={"page": 1}, model=UserList)

        # Post with validation
        new_user = await client.post("/users", json_data={"name": "John", "email": "john@example.com"}, model=User)

        print(f"Total users: {users.total}")
        print(f"Created user: {new_user.name}")


if __name__ == "__main__":
    asyncio.run(example())