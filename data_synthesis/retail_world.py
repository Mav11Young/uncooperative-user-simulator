import json
import random
from typing import Dict, List, Optional, Tuple

random.seed(42)

class RetailWorld:
    """
    世界模型 (World Model) - Enhanced Version
    职责：
    1. 管理数据库 (加载/索引)。
    2. 构建多维索引 (Metadata, User Index, Product Name Index)。
    3. 提供确定性的检索支持 (支持库存检查)。
    """
    
    def __init__(self, db_path: str = None, raw_db_data: Dict = None):
        if db_path:
            self.db = self._load_json(db_path)
        elif raw_db_data:
            self.db = raw_db_data
        else:
            raise ValueError("Either db_path or raw_db_data must be provided.")
            
        # 索引定义
        self.item_metadata: Dict[str, List[str]] = {} 
        self.item_id_to_product_name: Dict[str, str] = {}
        self.user_email_index: Dict[str, str] = {} # email -> user_id
        self.user_name_zip_index: Dict[Tuple[str, str, str], str] = {} # (first, last, zip) -> user_id
        self.product_name_index: Dict[str, str] = {} # product_name (lower) -> product_id
        
        self._build_indices()

    def _load_json(self, path: str) -> Dict:
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"Error loading DB from {path}: {e}")
            return {"products": {}, "users": {}, "orders": {}}

    def _build_indices(self):
        """一次性构建所有必要的索引"""
        self._enrich_product_knowledge()
        self._build_user_indices()
        self._build_item_id_to_name_map()
        
    def _build_item_id_to_name_map(self):
        """构建 item_id 到 产品名称 的映射"""
        products = self.db.get("products", {})
        for pid, product in products.items():
            product_name = product.get("name", "")
            variants = product.get("variants", {})
            for iid in variants.keys():
                self.item_id_to_product_name[iid] = product_name

    def _enrich_product_knowledge(self):
        products = self.db.get("products", {})
        
        for pid, product in products.items():
            # 1. Product Name Index
            p_name = product.get("name", "").lower()
            self.product_name_index[p_name] = pid
            
            variants = product.get("variants", {})
            if not variants:
                continue
            
            # 2. Variant Metadata
            prices = [v['price'] for v in variants.values()]
            if not prices: continue
            min_price = min(prices)
            max_price = max(prices)
            is_flat_pricing = (min_price == max_price)

            for iid, item in variants.items():
                tags = set()
                # A. 基础属性
                options = item.get("options", {})
                for value in options.values():
                    tags.add(str(value).lower())
                
                # # B. 价格属性
                # if not is_flat_pricing:
                #     if item['price'] == min_price:
                #         tags.add("cheapest")
                #     if item['price'] == max_price:
                #         tags.add("most expensive")
                
                self.item_metadata[iid] = list(tags)

    def _build_user_indices(self):
        """构建用户查找索引，对应 find_user_id 工具"""
        users = self.db.get("users", {})
        for uid, user in users.items():
            # Email Index
            email = user.get("email", "").lower()
            if email:
                self.user_email_index[email] = uid
            
            # Name + Zip Index
            first = user.get("name", {}).get("first_name", "").lower()
            last = user.get("name", {}).get("last_name", "").lower()
            zip_code = user.get("address", {}).get("zip", "")
            
            if first and last and zip_code:
                key = (first, last, zip_code)
                self.user_name_zip_index[key] = uid
                
    def get_item_name_by_item_id(self, item_id: str) -> Optional[str]:
        """根据产品 ID 查找名称"""
        if item_id in self.item_id_to_product_name:
            return self.item_id_to_product_name[item_id]
        return None
                
    def get_product_name_by_id(self, product_id: str) -> Optional[str]:
        """根据产品 ID 查找名称"""
        product = self.db['products'].get(product_id)
        if product:
            return product.get('name')
        return None
    
    def get_representative_item_by_order_id(self, order_id: str) -> Optional[Dict]:
        """根据订单 ID 获取代表性商品 (随机商品)"""
        order = self.db['orders'].get(order_id)
        if order and order.get('items'):
            chosen_item = random.choice(order['items'])
            return chosen_item
        return None

    def get_product_id_by_name(self, name: str) -> Optional[str]:
        """根据产品名称查找 ID"""
        return self.product_name_index.get(name.lower().strip())

    def get_user_id(self, email: str = None, name_zip: Tuple[str, str, str] = None) -> Optional[str]:
        """模拟 Tool: find_user_id_by..."""
        if email:
            return self.user_email_index.get(email.lower().strip())
        if name_zip:
            first, last, z = name_zip
            return self.user_name_zip_index.get((first.lower(), last.lower(), z))
        return None
    
    def get_item_tags(self, item_id: str) -> List[str]:
        """获取某个商品的标签列表"""
        return self.item_metadata.get(item_id, [])
    
    def get_payment_method_info(self, user_id: str, payment_id: str) -> Optional[Dict]:
        """[Req 1] 获取特定支付方式的详情，用于检查余额"""
        user = self.db['users'].get(user_id)
        if not user: return None
        return user.get('payment_methods', {}).get(payment_id)

    def check_order_uniqueness(self, user_id: str, product_name: str, options: List[str]) -> int:
        """
        通用唯一性检查器
        统计该用户的订单中，有多少个订单包含：指定名称且包含所有指定选项的商品。
        """
        user = self.db['users'].get(user_id)
        if not user: return 0
        
        matches = 0
        target_p_name = product_name.lower()
        target_opts = [o.lower() for o in options]
        
        for oid in user['orders']:
            order = self.db['orders'].get(oid)
            if not order: continue
            
            # 检查该订单中是否有任意一个 Item 满足所有条件
            order_match = False
            for item in order['items']:
                # 1. 检查名称
                if target_p_name not in item['name'].lower():
                    continue
                
                # 2. 检查选项 (必须包含 target_opts 中的所有项)
                # item options values: ["blue", "M", "cotton"]
                item_opt_values = [str(v).lower() for v in item.get('options', {}).values()]
                
                # 判断 target_opts 是否是 item_opt_values 的子集
                if all(req_opt in item_opt_values for req_opt in target_opts):
                    order_match = True
                    break
            
            if order_match:
                matches += 1
                
        return matches
    
    def get_payment_readable_name(self, payment_method) -> str:
        """
        获取支付方式的可读名称。
        """
        if payment_method['source'] == 'credit_card':
            return f"{payment_method['brand'].title()} (ending in {payment_method['last_four']})"
        elif payment_method['source'] == 'paypal':
            return "PayPal"
        elif payment_method['source'] == 'gift_card':
            return "Gift Card"
        else:
            return payment_method['source'].title()

    def find_items_by_criteria(self, product_id: str, criteria: List[str], must_be_available: bool = True) -> List[Dict]:
        """
        全能检索引擎
        Args:
            must_be_available: 新增参数，默认 True。Policy 要求换货/修改必须是 available 的商品。
        """
        product = self.db['products'].get(product_id)
        if not product:
            return []
            
        # 1. 预处理 Criteria (全转小写)
        normalized_criteria = [c.lower() for c in criteria]
        
        filter_tags = [t for t in normalized_criteria if t not in ["cheapest", "most expensive"]]
        # require_cheapest = "cheapest" in normalized_criteria
        # require_expensive = "most expensive" in normalized_criteria
        
        candidates = []
        
        # 2. 过滤
        for iid, variant in product['variants'].items():
            # [新增] 可用性检查
            if must_be_available and not variant.get('available', False):
                continue

            item_tags = self.item_metadata.get(iid, [])
            if all(req_tag in item_tags for req_tag in filter_tags):
                candidates.append(variant)
        
        if not candidates:
            return []
            
        # # 3. 价格筛选
        # if require_cheapest:
        #     min_p = min(c['price'] for c in candidates)
        #     candidates = [c for c in candidates if c['price'] == min_p]
        # elif require_expensive:
        #     max_p = max(c['price'] for c in candidates)
        #     candidates = [c for c in candidates if c['price'] == max_p]
            
        return candidates