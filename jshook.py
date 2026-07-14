"""兼容入口：允许使用 `python3 -m jshook` 调用现有本地 jshook。"""

from xhs_captcha_jshook import inspect_challenge_payload, main, save_selector_memory, solve_payload

__all__ = [
    "inspect_challenge_payload",
    "main",
    "save_selector_memory",
    "solve_payload",
]

if __name__ == "__main__":
    raise SystemExit(main())
