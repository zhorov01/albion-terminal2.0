from flask import Flask, request, jsonify, render_template
import requests
from datetime import datetime
import time

app = Flask(__name__)

def get_english_names():
    url = "https://raw.githubusercontent.com/broderickhyman/ao-bin-dumps/master/formatted/items.json"
    names_dict = {}
    try:
        resp = requests.get(url, timeout=5)
        for item in resp.json():
            if "UniqueName" in item and "LocalizedNames" in item and item["LocalizedNames"]:
                if "EN-US" in item["LocalizedNames"]:
                    names_dict[item["UniqueName"]] = item["LocalizedNames"]["EN-US"]
    except: pass
    return names_dict

def format_name(item_code, names_dict):
    base_id = item_code.split('@')[0]
    eng_name = names_dict.get(base_id, base_id)
    if "@1" in item_code: return f"{eng_name} (.1)"
    if "@2" in item_code: return f"{eng_name} (.2)"
    if "@3" in item_code: return f"{eng_name} (.3)"
    return f"{eng_name} (.0)"

def get_precise_time(date_str):
    if not date_str or "0001" in date_str: return 999999, "n/a"
    try:
        clean_date = date_str.split('.')[0].replace('Z', '')
        dt = datetime.strptime(clean_date, '%Y-%m-%dT%H:%M:%S')
        diff = (datetime.utcnow() - dt).total_seconds()
        if diff < 60: return diff, f"{int(diff)}s"
        if diff < 3600: return diff, f"{int(diff//60)}m"
        return diff, f"{int(diff//3600)}h"
    except: return 999999, "old"

# НОВАЯ ФУНКЦИЯ: Проверка количества продаж в день
def get_daily_volume(item, city):
    url = f"https://europe.albion-online-data.com/api/v2/stats/history/{item}?locations={city}&time-scale=24"
    try:
        resp = requests.get(url, timeout=3)
        data = resp.json()
        if data and len(data) > 0:
            history = data[0].get('data', [])
            if history: return history[-1].get('item_count', 0)
        return 0
    except: return 0

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/scan', methods=['POST'])
def scan_market():
    data = request.json
    print("\n[*] Запрос с сайта получен! Начинаю обработку...")
    
    has_premium = data.get('has_premium', True)
    categories = data.get('categories', [])
    tiers = data.get('tiers', [])
    enchants = data.get('enchants', [])
    min_profit = int(data.get('min_profit', 3000))
    max_age_sec = int(data.get('max_age', 15)) * 60
    min_volume = int(data.get('min_volume', 5)) # НОВЫЙ ФИЛЬТР

    if not categories or not tiers:
        return jsonify({"error": "Выберите категории и тиры!"}), 400

    names_dict = get_english_names()
    cities = ["Martlock", "FortSterling", "Caerleon", "Thetford", "Bridgewatch", "Lymhurst"]
    
    items_to_scan = []
    for t in tiers:
        for c in categories:
            base_item = f"T{t}_{c}"
            for e in enchants:
                items_to_scan.append(f"{base_item}@{e}" if int(e) > 0 else base_item)

    print(f"[*] Сгенерировано {len(items_to_scan)} предметов. Ищем профит...")

    tax_sale = 0.04 if has_premium else 0.08
    tax_setup = 0.025
    total_tax = tax_sale + tax_setup
    
    flip_deals = []
    transport_deals = []
    
    chunk_size = 40
    base_url = "https://europe.albion-online-data.com/api/v2/stats/prices"

    for i in range(0, len(items_to_scan), chunk_size):
        chunk = items_to_scan[i:i + chunk_size]
        url = f"{base_url}/{','.join(chunk)}?locations={','.join(cities)}&qualities=1,2"
        
        try:
            resp = requests.get(url, timeout=10)
            market = {}
            for d in resp.json():
                iid, city = d['item_id'], d['city']
                if iid not in market: market[iid] = {}
                if city not in market[iid] or (d['sell_price_min'] < market[iid][city]['sell_price_min'] and d['sell_price_min'] > 0):
                    market[iid][city] = d

            for iid in chunk:
                if iid not in market: continue
                
                # --- ЛОГИКА ФЛИППИНГА ---
                for city in cities:
                    if city in market[iid]:
                        d = market[iid][city]
                        s_min, b_max = d.get('sell_price_min', 0), d.get('buy_price_max', 0)
                        age_sec, time_str = get_precise_time(d.get('sell_price_min_date'))
                        
                        if age_sec <= max_age_sec and s_min > 500 and b_max > 500:
                            cost = (b_max + 1) * (1 + tax_setup)
                            profit = (s_min - 1) * (1 - total_tax) - cost
                            perc = (profit/cost)*100
                            if profit >= min_profit and perc >= 3.0:
                                # Проверяем объем продаж ТОЛЬКО для выгодных сделок (чтобы не тормозить)
                                vol = get_daily_volume(iid, city)
                                if vol >= min_volume:
                                    flip_deals.append({
                                        "item": format_name(iid, names_dict), "city": city,
                                        "buy": int(b_max+1), "sell": int(s_min-1), "profit": int(profit),
                                        "perc": round(perc, 1), "vol": vol, "time": time_str, "id": iid
                                    })

                # --- ЛОГИКА ПЕРЕВОЗКИ ---
                for cb in cities:
                    for cs in cities:
                        if cb == cs or cb not in market[iid] or cs not in market[iid]: continue
                        pb = market[iid][cb].get('sell_price_min', 0)
                        ps = market[iid][cs].get('sell_price_min', 0)
                        age_sec, time_str = get_precise_time(market[iid][cs].get('sell_price_min_date'))
                        
                        if age_sec <= max_age_sec and pb > 500 and ps > 500:
                            profit = (ps - 1) * (1 - total_tax) - pb
                            perc = (profit/pb)*100
                            if profit >= min_profit and perc >= 5.0:
                                vol = get_daily_volume(iid, cs)
                                if vol >= min_volume:
                                    transport_deals.append({
                                        "item": format_name(iid, names_dict), "route": f"{cb} ➔ {cs}",
                                        "buy": int(pb), "sell": int(ps-1), "profit": int(profit),
                                        "perc": round(perc, 1), "vol": vol, "time": time_str, "id": iid
                                    })
        except: continue
        time.sleep(0.15)

    flip_deals.sort(key=lambda x: x['profit'], reverse=True)
    transport_deals.sort(key=lambda x: x['profit'], reverse=True)
    
    print(f"[*] Готово! Флипов: {len(flip_deals)}, Перевозок: {len(transport_deals)}")
    return jsonify({"flip": flip_deals, "transport": transport_deals})

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)