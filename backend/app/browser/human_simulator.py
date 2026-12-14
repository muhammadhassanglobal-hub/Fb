from __future__ import annotations

import asyncio
import random
from typing import Any


class HumanBehaviorSimulator:
    """
    Simulates realistic human interaction patterns inside Playwright pages:
    - Cubic Bezier mouse trajectories with natural micro-jitter
    - Variable WPM keystroke cadence with occasional realistic typo + Backspace fix
    - Organic reading pauses and smooth mouse-wheel scrolling
    """

    def __init__(self) -> None:
        self._last_x: float = 420.0
        self._last_y: float = 340.0

    @staticmethod
    async def random_pause(min_sec: float = 0.8, max_sec: float = 2.4) -> None:
        mean = (min_sec + max_sec) / 2.0
        sigma = (max_sec - min_sec) / 4.0
        delay = max(min_sec, min(max_sec, random.gauss(mean, sigma)))
        await asyncio.sleep(delay)

    @staticmethod
    def _cubic_bezier(
        p0: tuple[float, float],
        p1: tuple[float, float],
        p2: tuple[float, float],
        p3: tuple[float, float],
        steps: int,
    ) -> list[tuple[float, float]]:
        points: list[tuple[float, float]] = []
        for i in range(1, steps + 1):
            t = i / steps
            u = 1.0 - t
            x = (u**3 * p0[0]) + (3 * u**2 * t * p1[0]) + (3 * u * t**2 * p2[0]) + (t**3 * p3[0])
            y = (u**3 * p0[1]) + (3 * u**2 * t * p1[1]) + (3 * u * t**2 * p2[1]) + (t**3 * p3[1])
            points.append((x + random.uniform(-1.2, 1.2), y + random.uniform(-1.2, 1.2)))
        return points

    async def move_mouse_naturally(self, page: Any, target_x: float, target_y: float) -> None:
        start = (self._last_x, self._last_y)
        end = (target_x, target_y)
        dx = end[0] - start[0]
        dy = end[1] - start[1]

        ctrl1 = (
            start[0] + dx * random.uniform(0.2, 0.4) + random.uniform(-45, 45),
            start[1] + dy * random.uniform(0.15, 0.35) + random.uniform(-45, 45),
        )
        ctrl2 = (
            start[0] + dx * random.uniform(0.6, 0.85) + random.uniform(-30, 30),
            start[1] + dy * random.uniform(0.65, 0.9) + random.uniform(-30, 30),
        )

        steps = random.randint(14, 26)
        for px, py in self._cubic_bezier(start, ctrl1, ctrl2, end, steps):
            await page.mouse.move(max(1.0, px), max(1.0, py))
            await asyncio.sleep(random.uniform(0.006, 0.019))

        self._last_x, self._last_y = target_x, target_y

    async def human_click(self, page: Any, locator: Any) -> None:
        await locator.wait_for(state="visible", timeout=15000)
        box = await locator.bounding_box()
        if box:
            tx = box["x"] + box["width"] * random.uniform(0.32, 0.68)
            ty = box["y"] + box["height"] * random.uniform(0.32, 0.68)
            await self.move_mouse_naturally(page, tx, ty)
            await asyncio.sleep(random.uniform(0.08, 0.22))
            await page.mouse.down()
            await asyncio.sleep(random.uniform(0.04, 0.11))
            await page.mouse.up()
        else:
            await locator.click(delay=random.randint(45, 110))
        await self.random_pause(0.4, 1.1)

    async def human_type(
        self,
        page: Any,
        locator: Any,
        text: str,
        clear_first: bool = True,
        allow_occasional_typo: bool = True,
    ) -> None:
        await self.human_click(page, locator)
        if clear_first:
            await page.keyboard.press("Control+A")
            await asyncio.sleep(random.uniform(0.05, 0.14))
            await page.keyboard.press("Backspace")
            await asyncio.sleep(random.uniform(0.12, 0.28))

        neighbor_keys = "asdfghjklqwertyuiop"
        for idx, ch in enumerate(text):
            if ch == "\n":
                await page.keyboard.press("Shift+Enter")
                await asyncio.sleep(random.uniform(0.15, 0.35))
                continue

            # 1.5% probability of natural single-character slip + immediate Backspace correction
            if (
                allow_occasional_typo
                and ch.isalpha()
                and idx > 3
                and random.random() < 0.015
            ):
                wrong_char = random.choice(neighbor_keys)
                await page.keyboard.type(wrong_char)
                await asyncio.sleep(random.uniform(0.12, 0.26))
                await page.keyboard.press("Backspace")
                await asyncio.sleep(random.uniform(0.09, 0.20))

            await page.keyboard.type(ch)

            # Natural pause after spaces and punctuation
            if ch in (" ", ".", ",", "!", ":"):
                await asyncio.sleep(random.uniform(0.08, 0.22))
            else:
                await asyncio.sleep(random.uniform(0.035, 0.115))

        await self.random_pause(0.4, 1.0)

    async def smooth_scroll(self, page: Any, total_pixels: int = 550) -> None:
        scrolled = 0
        direction = 1 if total_pixels >= 0 else -1
        target = abs(total_pixels)
        while scrolled < target:
            step = min(random.randint(90, 210), target - scrolled)
            await page.mouse.wheel(0, step * direction)
            scrolled += step
            await asyncio.sleep(random.uniform(0.09, 0.24))
        await self.random_pause(0.5, 1.3)


human_sim = HumanBehaviorSimulator()
