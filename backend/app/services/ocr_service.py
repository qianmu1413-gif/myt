"""
本地OCR服务
集成PaddleOCR和Tesseract，提供快速文本识别能力
"""
import asyncio
from typing import Optional, Tuple, List
from io import BytesIO
import numpy as np
from PIL import Image
from loguru import logger
from aiocache import cached


class OCRService:
    """本地OCR服务"""

    def __init__(self):
        self._paddle_ocr = None
        self._tesseract_available = False
        self._init_ocr()

    def _init_ocr(self):
        """初始化OCR引擎"""
        try:
            # 延迟导入，避免启动时加载
            from paddleocr import PaddleOCR
            self._paddle_ocr = PaddleOCR(
                use_angle_cls=True,
                lang="ch",
                show_log=False,
                use_gpu=False  # 使用CPU
            )
            logger.info("PaddleOCR初始化成功")
        except Exception as e:
            logger.warning(f"PaddleOCR初始化失败: {str(e)}")

        try:
            import pytesseract
            pytesseract.get_tesseract_version()
            self._tesseract_available = True
            logger.info("Tesseract初始化成功")
        except Exception as e:
            logger.warning(f"Tesseract初始化失败: {str(e)}")

    def _bytes_to_numpy(self, image_bytes: bytes) -> np.ndarray:
        """将字节流转换为numpy数组"""
        img = Image.open(BytesIO(image_bytes))
        return np.array(img)

    @cached(ttl=60)  # 缓存60秒
    async def recognize_text(self, image_bytes: bytes) -> List[Tuple[str, float]]:
        """
        识别图片中的所有文本

        Args:
            image_bytes: 图片字节流

        Returns:
            [(文本, 置信度), ...]
        """
        if not self._paddle_ocr:
            logger.error("PaddleOCR未初始化")
            return []

        try:
            img_array = self._bytes_to_numpy(image_bytes)

            # 在线程池中执行OCR（避免阻塞）
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None,
                lambda: self._paddle_ocr.ocr(img_array, cls=True)
            )

            # 解析结果
            texts = []
            if result and result[0]:
                for line in result[0]:
                    text = line[1][0]
                    confidence = line[1][1]
                    texts.append((text, confidence))

            logger.debug(f"识别到 {len(texts)} 个文本")
            return texts

        except Exception as e:
            logger.error(f"文本识别失败: {str(e)}")
            return []

    async def find_text_position(
        self,
        image_bytes: bytes,
        target_text: str
    ) -> Optional[Tuple[int, int]]:
        """
        查找文本在图片中的位置

        Args:
            image_bytes: 图片字节流
            target_text: 目标文本

        Returns:
            (x, y) 中心坐标，未找到返回None
        """
        if not self._paddle_ocr:
            return None

        try:
            img_array = self._bytes_to_numpy(image_bytes)

            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None,
                lambda: self._paddle_ocr.ocr(img_array, cls=True)
            )

            if result and result[0]:
                for line in result[0]:
                    text = line[1][0]
                    if target_text in text:
                        # 计算边界框中心点
                        box = line[0]
                        x = int((box[0][0] + box[2][0]) / 2)
                        y = int((box[0][1] + box[2][1]) / 2)
                        logger.info(f"找到文本 '{target_text}' 在 ({x}, {y})")
                        return (x, y)

            logger.warning(f"未找到文本: {target_text}")
            return None

        except Exception as e:
            logger.error(f"查找文本失败: {str(e)}")
            return None

    async def contains_text(self, image_bytes: bytes, target_text: str) -> bool:
        """
        检查图片中是否包含指定文本

        Args:
            image_bytes: 图片字节流
            target_text: 目标文本

        Returns:
            是否包含
        """
        texts = await self.recognize_text(image_bytes)
        for text, _ in texts:
            if target_text in text:
                return True
        return False

    async def recognize_digits(self, image_bytes: bytes) -> Optional[str]:
        """
        识别数字验证码（使用Tesseract，速度更快）

        Args:
            image_bytes: 图片字节流

        Returns:
            识别的数字，失败返回None
        """
        if not self._tesseract_available:
            # 降级到PaddleOCR
            texts = await self.recognize_text(image_bytes)
            if texts:
                # 提取数字
                import re
                for text, _ in texts:
                    digits = re.findall(r'\d+', text)
                    if digits:
                        return ''.join(digits)
            return None

        try:
            import pytesseract

            img = Image.open(BytesIO(image_bytes))

            # 预处理：转灰度、二值化
            img = img.convert('L')

            # 在线程池中执行
            loop = asyncio.get_event_loop()
            text = await loop.run_in_executor(
                None,
                lambda: pytesseract.image_to_string(
                    img,
                    config='--psm 7 digits'  # 单行数字模式
                )
            )

            # 清理结果
            import re
            digits = re.findall(r'\d+', text)
            if digits:
                result = ''.join(digits)
                logger.info(f"识别数字: {result}")
                return result

            return None

        except Exception as e:
            logger.error(f"数字识别失败: {str(e)}")
            return None

    async def recognize_captcha(self, image_bytes: bytes) -> Optional[str]:
        """
        识别验证码（智能选择识别方案）

        Args:
            image_bytes: 图片字节流

        Returns:
            验证码文本
        """
        # 先尝试快速的数字识别
        digits = await self.recognize_digits(image_bytes)
        if digits and len(digits) >= 4:
            return digits

        # 降级到通用OCR
        texts = await self.recognize_text(image_bytes)
        if texts:
            # 返回置信度最高的文本
            texts.sort(key=lambda x: x[1], reverse=True)
            return texts[0][0]

        return None

    async def extract_region_text(
        self,
        image_bytes: bytes,
        x: int,
        y: int,
        width: int,
        height: int
    ) -> Optional[str]:
        """
        提取指定区域的文本

        Args:
            image_bytes: 图片字节流
            x, y: 左上角坐标
            width, height: 区域宽高

        Returns:
            识别的文本
        """
        try:
            img = Image.open(BytesIO(image_bytes))
            # 裁剪区域
            region = img.crop((x, y, x + width, y + height))

            # 转换为字节流
            buffer = BytesIO()
            region.save(buffer, format='PNG')
            region_bytes = buffer.getvalue()

            # 识别文本
            texts = await self.recognize_text(region_bytes)
            if texts:
                return texts[0][0]

            return None

        except Exception as e:
            logger.error(f"区域文本提取失败: {str(e)}")
            return None


# 全局单例
_ocr_service = None


def get_ocr_service() -> OCRService:
    """获取OCR服务单例"""
    global _ocr_service
    if _ocr_service is None:
        _ocr_service = OCRService()
    return _ocr_service
