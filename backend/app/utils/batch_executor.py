"""
批量执行器
支持并发控制、智能延迟、失败重试
"""
import asyncio
import random
from typing import List, Callable, Dict, Any, Optional
from loguru import logger
from tenacity import retry, stop_after_attempt, wait_exponential


class BatchExecutor:
    """批量任务执行器"""

    def __init__(
        self,
        max_concurrent: int = 20,
        min_delay: float = 30.0,
        max_delay: float = 90.0,
        max_retries: int = 3
    ):
        """
        初始化批量执行器

        Args:
            max_concurrent: 最大并发数
            min_delay: 最小延迟（秒）
            max_delay: 最大延迟（秒）
            max_retries: 最大重试次数
        """
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.max_retries = max_retries

        # 统计信息
        self.total = 0
        self.success = 0
        self.failed = 0
        self.in_progress = 0

    async def _execute_with_limit(
        self,
        task: Callable,
        task_id: str,
        enable_delay: bool = True
    ) -> Dict[str, Any]:
        """
        带限流的任务执行

        Args:
            task: 任务函数
            task_id: 任务ID
            enable_delay: 是否启用延迟

        Returns:
            执行结果
        """
        async with self.semaphore:
            self.in_progress += 1
            logger.info(f"开始执行任务 {task_id} (进行中: {self.in_progress}/{self.total})")

            try:
                # 执行任务（带重试）
                result = await self._execute_with_retry(task, task_id)

                # 统计结果
                if result.get("success"):
                    self.success += 1
                    logger.info(f"任务 {task_id} 成功 (成功: {self.success}/{self.total})")
                else:
                    self.failed += 1
                    logger.warning(f"任务 {task_id} 失败 (失败: {self.failed}/{self.total})")

                # 随机延迟（避免检测）
                if enable_delay:
                    delay = random.uniform(self.min_delay, self.max_delay)
                    logger.debug(f"延迟 {delay:.1f} 秒")
                    await asyncio.sleep(delay)

                return result

            except Exception as e:
                self.failed += 1
                logger.error(f"任务 {task_id} 异常: {str(e)}")
                return {"success": False, "task_id": task_id, "error": str(e)}

            finally:
                self.in_progress -= 1

    async def _execute_with_retry(
        self,
        task: Callable,
        task_id: str
    ) -> Dict[str, Any]:
        """
        带重试的任务执行

        Args:
            task: 任务函数
            task_id: 任务ID

        Returns:
            执行结果
        """
        for attempt in range(1, self.max_retries + 1):
            try:
                result = await task()

                # 如果成功，直接返回
                if result.get("success"):
                    return result

                # 如果失败但还有重试次数
                if attempt < self.max_retries:
                    wait_time = 2 ** attempt  # 指数退避
                    logger.warning(
                        f"任务 {task_id} 第 {attempt} 次尝试失败，"
                        f"{wait_time}秒后重试"
                    )
                    await asyncio.sleep(wait_time)
                else:
                    logger.error(f"任务 {task_id} 重试 {self.max_retries} 次后仍失败")
                    return result

            except Exception as e:
                if attempt < self.max_retries:
                    wait_time = 2 ** attempt
                    logger.warning(
                        f"任务 {task_id} 第 {attempt} 次尝试异常: {str(e)}，"
                        f"{wait_time}秒后重试"
                    )
                    await asyncio.sleep(wait_time)
                else:
                    logger.error(f"任务 {task_id} 重试 {self.max_retries} 次后仍异常")
                    raise

        return {"success": False, "task_id": task_id, "error": "重试次数耗尽"}

    async def execute_batch(
        self,
        tasks: List[Callable],
        task_ids: Optional[List[str]] = None,
        enable_delay: bool = True
    ) -> List[Dict[str, Any]]:
        """
        批量执行任务

        Args:
            tasks: 任务函数列表
            task_ids: 任务ID列表（可选）
            enable_delay: 是否启用延迟

        Returns:
            执行结果列表
        """
        # 重置统计
        self.total = len(tasks)
        self.success = 0
        self.failed = 0
        self.in_progress = 0

        # 生成任务ID
        if task_ids is None:
            task_ids = [f"task_{i+1}" for i in range(len(tasks))]

        logger.info(f"开始批量执行 {self.total} 个任务，最大并发: {self.semaphore._value}")

        # 并发执行
        results = await asyncio.gather(
            *[
                self._execute_with_limit(task, task_id, enable_delay)
                for task, task_id in zip(tasks, task_ids)
            ],
            return_exceptions=True
        )

        # 处理异常结果
        processed_results = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                processed_results.append({
                    "success": False,
                    "task_id": task_ids[i],
                    "error": str(result)
                })
            else:
                processed_results.append(result)

        # 输出统计
        logger.info(
            f"批量执行完成: 总数 {self.total}, "
            f"成功 {self.success}, 失败 {self.failed}, "
            f"成功率 {self.success/self.total*100:.1f}%"
        )

        return processed_results

    async def execute_sequential(
        self,
        tasks: List[Callable],
        task_ids: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """
        顺序执行任务（用于测试或特殊场景）

        Args:
            tasks: 任务函数列表
            task_ids: 任务ID列表（可选）

        Returns:
            执行结果列表
        """
        # 重置统计
        self.total = len(tasks)
        self.success = 0
        self.failed = 0

        # 生成任务ID
        if task_ids is None:
            task_ids = [f"task_{i+1}" for i in range(len(tasks))]

        logger.info(f"开始顺序执行 {self.total} 个任务")

        results = []
        for task, task_id in zip(tasks, task_ids):
            try:
                result = await self._execute_with_retry(task, task_id)
                results.append(result)

                if result.get("success"):
                    self.success += 1
                else:
                    self.failed += 1

                # 延迟
                delay = random.uniform(self.min_delay, self.max_delay)
                await asyncio.sleep(delay)

            except Exception as e:
                self.failed += 1
                results.append({
                    "success": False,
                    "task_id": task_id,
                    "error": str(e)
                })

        logger.info(
            f"顺序执行完成: 总数 {self.total}, "
            f"成功 {self.success}, 失败 {self.failed}"
        )

        return results

    def get_statistics(self) -> Dict[str, Any]:
        """
        获取执行统计

        Returns:
            统计信息
        """
        return {
            "total": self.total,
            "success": self.success,
            "failed": self.failed,
            "in_progress": self.in_progress,
            "success_rate": self.success / self.total if self.total > 0 else 0
        }


class SmartBatchExecutor(BatchExecutor):
    """智能批量执行器（动态调整并发和延迟）"""

    def __init__(
        self,
        initial_concurrent: int = 20,
        min_delay: float = 30.0,
        max_delay: float = 90.0,
        max_retries: int = 3
    ):
        super().__init__(initial_concurrent, min_delay, max_delay, max_retries)
        self.initial_concurrent = initial_concurrent
        self.failure_count = 0
        self.consecutive_failures = 0

    async def _execute_with_limit(
        self,
        task: Callable,
        task_id: str,
        enable_delay: bool = True
    ) -> Dict[str, Any]:
        """重写执行方法，添加动态调整逻辑"""
        result = await super()._execute_with_limit(task, task_id, enable_delay)

        # 根据失败情况动态调整
        if not result.get("success"):
            self.consecutive_failures += 1

            # 连续失败3次，降低并发
            if self.consecutive_failures >= 3:
                new_concurrent = max(5, self.semaphore._value // 2)
                logger.warning(
                    f"连续失败 {self.consecutive_failures} 次，"
                    f"降低并发: {self.semaphore._value} -> {new_concurrent}"
                )
                self.semaphore = asyncio.Semaphore(new_concurrent)
                self.consecutive_failures = 0

            # 增加延迟
            if self.consecutive_failures >= 2:
                extra_delay = random.uniform(30, 60)
                logger.warning(f"增加额外延迟: {extra_delay:.1f} 秒")
                await asyncio.sleep(extra_delay)
        else:
            self.consecutive_failures = 0

        return result
