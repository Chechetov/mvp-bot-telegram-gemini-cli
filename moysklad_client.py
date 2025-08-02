# -*- coding: utf-8 -*-
"""
МойСклад API клиент для проверки остатков товаров
Включает безопасные ограничения для защиты коммерческой информации
"""

import requests
import base64
import logging
import json
from typing import Dict, Optional, Tuple
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)


class InventoryStatus(Enum):
    """Статусы наличия товара"""
    AVAILABLE = "available"           # Есть в наличии
    LOW_STOCK = "low_stock"          # Мало на складе
    OUT_OF_STOCK = "out_of_stock"    # Нет в наличии
    LARGE_ORDER = "large_order"      # Большой заказ - требует согласования
    UNKNOWN = "unknown"              # Неизвестно


@dataclass
class InventoryInfo:
    """Информация о наличии товара"""
    status: InventoryStatus
    message: str
    can_fulfill: bool
    requested_quantity: int


class MoySkładClient:
    """Клиент для работы с МойСклад API"""
    
    def __init__(self, username: str, password: str, base_url: str = "https://api.moysklad.ru/api/remap/1.2"):
        self.username = username
        self.password = password
        self.base_url = base_url
        self.session = requests.Session()
        
        # Настройка Basic Auth
        credentials = f"{username}:{password}"
        encoded_credentials = base64.b64encode(credentials.encode('utf-8')).decode('utf-8')
        self.session.headers.update({
            'Authorization': f'Basic {encoded_credentials}',
            'Accept': 'application/json',
            'Content-Type': 'application/json'
        })
        
        # Настройки безопасности
        self.MAX_SAFE_QUANTITY = 30  # Максимальное количество без дополнительных проверок
        self.LOW_STOCK_THRESHOLD = 5  # Порог "мало товара"
    
    def check_inventory_safe(self, product_id: str, requested_quantity: int) -> InventoryInfo:
        """
        Безопасная проверка остатков с ограничениями безопасности
        
        Args:
            product_id: ID товара в МойСклад
            requested_quantity: Запрашиваемое количество
            
        Returns:
            InventoryInfo с безопасной информацией о наличии
        """
        try:
            # Проверка на большие заказы - сразу требуют согласования
            if requested_quantity > self.MAX_SAFE_QUANTITY:
                logger.info(f"Large order request: {requested_quantity} items for product {product_id}")
                return InventoryInfo(
                    status=InventoryStatus.LARGE_ORDER,
                    message="Для больших заказов необходимо индивидуальное согласование. Свяжитесь с менеджером.",
                    can_fulfill=False,  # Требует ручного подтверждения
                    requested_quantity=requested_quantity
                )
            
            # Получаем актуальные остатки
            stock_data = self._get_product_stock(product_id)
            
            if stock_data is None:
                return InventoryInfo(
                    status=InventoryStatus.UNKNOWN,
                    message="Не удалось проверить наличие товара. Уточните у менеджера.",
                    can_fulfill=False,
                    requested_quantity=requested_quantity
                )
            
            available_quantity = stock_data.get('available', 0)
            
            # Логика безопасного определения статуса
            return self._determine_safe_status(available_quantity, requested_quantity)
            
        except Exception as e:
            logger.error(f"Error checking inventory for product {product_id}: {e}")
            return InventoryInfo(
                status=InventoryStatus.UNKNOWN,
                message="Произошла ошибка при проверке наличия. Уточните у менеджера.",
                can_fulfill=False,
                requested_quantity=requested_quantity
            )
    
    def _get_product_stock(self, product_id: str) -> Optional[Dict]:
        """
        Получает данные об остатках конкретного товара
        
        Args:
            product_id: ID товара в МойСклад
            
        Returns:
            Словарь с данными остатков или None при ошибке
        """
        try:
            url = f"{self.base_url}/report/stock/all/current"
            params = {
                'filter': f'assortmentId={product_id}',
                'limit': 1
            }
            
            response = self.session.get(url, params=params, timeout=10)
            response.raise_for_status()
            
            data = response.json()
            rows = data.get('rows', [])
            
            if not rows:
                logger.warning(f"Product {product_id} not found in inventory")
                return None
                
            # Возвращаем первую запись (должна быть единственной)
            stock_info = rows[0]
            
            logger.info(f"Stock check for {product_id}: available={stock_info.get('available', 0)}")
            return stock_info
            
        except requests.RequestException as e:
            logger.error(f"API request failed for product {product_id}: {e}")
            return None
        except (json.JSONDecodeError, KeyError) as e:
            logger.error(f"Invalid API response for product {product_id}: {e}")
            return None
    
    def _determine_safe_status(self, available_quantity: int, requested_quantity: int) -> InventoryInfo:
        """
        Определяет безопасный статус наличия товара без раскрытия точных остатков
        
        Args:
            available_quantity: Фактическое количество на складе
            requested_quantity: Запрашиваемое количество
            
        Returns:
            InventoryInfo с безопасной информацией
        """
        # Нет товара
        if available_quantity == 0:
            return InventoryInfo(
                status=InventoryStatus.OUT_OF_STOCK,
                message="К сожалению, товара нет в наличии. Ожидается поступление.",
                can_fulfill=False,
                requested_quantity=requested_quantity
            )
        
        # Запрашиваемое количество больше чем есть
        if requested_quantity > available_quantity:
            # Если остатки маленькие - говорим прямо
            if available_quantity <= self.LOW_STOCK_THRESHOLD:
                return InventoryInfo(
                    status=InventoryStatus.LOW_STOCK,
                    message=f"В наличии только {available_quantity} шт. Можем предложить имеющееся количество или ожидать поступления.",
                    can_fulfill=False,
                    requested_quantity=requested_quantity
                )
            else:
                # Если остатки большие - не раскрываем точное количество
                return InventoryInfo(
                    status=InventoryStatus.LOW_STOCK,
                    message="Запрашиваемое количество превышает текущие остатки. Уточните возможность поставки у менеджера.",
                    can_fulfill=False,
                    requested_quantity=requested_quantity
                )
        
        # Товар есть в достаточном количестве
        if available_quantity >= requested_quantity:
            return InventoryInfo(
                status=InventoryStatus.AVAILABLE,
                message="Товар есть в наличии.",
                can_fulfill=True,
                requested_quantity=requested_quantity
            )
        
        # Fallback
        return InventoryInfo(
            status=InventoryStatus.UNKNOWN,
            message="Уточните наличие у менеджера.",
            can_fulfill=False,
            requested_quantity=requested_quantity
        )
    
    def test_connection(self) -> bool:
        """
        Тестирует подключение к МойСклад API
        
        Returns:
            True если подключение успешно
        """
        try:
            url = f"{self.base_url}/entity/counterparty"
            params = {'limit': 1}
            
            response = self.session.get(url, params=params, timeout=5)
            response.raise_for_status()
            
            logger.info("МойСклад API connection test successful")
            return True
            
        except Exception as e:
            logger.error(f"МойСклад API connection test failed: {e}")
            return False


def create_moysklad_client(username: str, password: str) -> MoySkładClient:
    """
    Создает и проверяет клиент МойСклад
    
    Args:
        username: Имя пользователя
        password: Пароль
        
    Returns:
        Настроенный клиент МойСклад
        
    Raises:
        ConnectionError: Если не удается подключиться к API
    """
    client = MoySkładClient(username, password)
    
    if not client.test_connection():
        raise ConnectionError("Не удалось подключиться к МойСклад API")
        
    return client