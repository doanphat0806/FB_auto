#!/usr/bin/env python3
"""
Facebook Automation Dashboard - Backend Server
Hỗ trợ: Đăng bài Page, Đăng Reels, Tạo Campaign Ads
"""

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import requests
import os
import json
import time
import uuid
import sqlite3
import re
from datetime import datetime
from werkzeug.utils import secure_filename

app = Flask(__name__, static_folder='static', template_folder='templates')
CORS(app)

UPLOAD_FOLDER = 'uploads'
ALLOWED_EXTENSIONS = {'mp4', 'mov', 'avi', 'jpg', 'jpeg', 'png', 'gif'}
VIDEO_EXTENSIONS = {'mp4', 'mov', 'avi'}
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = int(os.environ.get('MAX_UPLOAD_MB', '2000')) * 1024 * 1024
DATABASE_PATH = os.environ.get('DATABASE_PATH', os.path.join('data', 'fb_automation.db'))
APP_PASSWORD = os.environ.get('APP_PASSWORD', '').strip()

FB_API_VERSION = 'v21.0'
FB_API_BASE = f'https://graph.facebook.com/{FB_API_VERSION}'

# ─── Bảo vệ dashboard khi deploy public ──────────────────────────────────────
@app.before_request
def require_app_password():
    public_endpoints = {'index', 'static_files'}
    if not APP_PASSWORD or request.endpoint in public_endpoints:
        return None

    if request.headers.get('X-App-Password') == APP_PASSWORD:
        return None

    return jsonify({'success': False, 'error': 'Cần mật khẩu dashboard'}), 401

# ─── Lịch sử hoạt động (in-memory) ─────────────────────────────────────────
activity_log = []

def get_db():
    db_dir = os.path.dirname(DATABASE_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS saved_tokens (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                token TEXT NOT NULL,
                user_id TEXT,
                user_name TEXT,
                updated_at TEXT NOT NULL
            )
        """)

def mask_token(token):
    if not token:
        return ''
    if len(token) <= 14:
        return token[:3] + '...'
    return f"{token[:8]}...{token[-6:]}"

def save_user_token(token, user):
    with get_db() as conn:
        conn.execute("""
            INSERT INTO saved_tokens (id, token, user_id, user_name, updated_at)
            VALUES (1, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                token = excluded.token,
                user_id = excluded.user_id,
                user_name = excluded.user_name,
                updated_at = excluded.updated_at
        """, (
            token,
            user.get('id', ''),
            user.get('name', ''),
            datetime.now().isoformat(timespec='seconds')
        ))

def get_saved_token_row():
    with get_db() as conn:
        return conn.execute("SELECT * FROM saved_tokens WHERE id = 1").fetchone()

def get_saved_token():
    row = get_saved_token_row()
    return row['token'] if row else ''

def delete_saved_token():
    with get_db() as conn:
        conn.execute("DELETE FROM saved_tokens WHERE id = 1")

def saved_token_info():
    row = get_saved_token_row()
    if not row:
        return {'has_token': False}
    return {
        'has_token': True,
        'user': {
            'id': row['user_id'],
            'name': row['user_name']
        },
        'updated_at': row['updated_at'],
        'masked_token': mask_token(row['token'])
    }

def resolve_user_token(data):
    data = data or {}
    token = (data.get('token') or '').strip()
    if token:
        return token
    if data.get('use_saved_token'):
        return get_saved_token()
    return ''

def verify_facebook_token(token):
    resp = requests.get(f'{FB_API_BASE}/me', params={
        'access_token': token,
        'fields': 'id,name'
    }, timeout=10)
    result = resp.json()
    if 'error' in result:
        return False, None, result['error'].get('message', 'Token không hợp lệ')
    return True, result, ''

def extract_video_id_from_url(*urls):
    for url in urls:
        if not url:
            continue
        match = re.search(r'/(?:reel|videos)/(\d+)', url)
        if match:
            return match.group(1)
        match = re.search(r'[?&]v=(\d+)', url)
        if match:
            return match.group(1)
    return ''

def normalize_page_post(post):
    attachments = post.get('attachments', {}).get('data', [])
    attachment = attachments[0] if attachments else {}
    target = attachment.get('target') or {}
    permalink_url = post.get('permalink_url') or target.get('url') or ''
    media_type = attachment.get('media_type') or attachment.get('type') or post.get('status_type', '')
    target_id = target.get('id', '')
    video_id = ''
    if 'video' in (media_type or '').lower():
        video_id = target_id
    video_id = video_id or extract_video_id_from_url(permalink_url, target.get('url', ''))

    return {
        'id': post.get('id', ''),
        'object_story_id': post.get('id', ''),
        'message': post.get('message', ''),
        'story': post.get('story', ''),
        'created_time': post.get('created_time', ''),
        'permalink_url': permalink_url,
        'status_type': post.get('status_type', ''),
        'media_type': media_type,
        'title': attachment.get('title', ''),
        'description': attachment.get('description', ''),
        'target_id': target_id,
        'video_id': video_id,
        'full_picture': post.get('full_picture', '')
    }

def log_activity(action, status, detail, page_name=""):
    activity_log.insert(0, {
        "time": datetime.now().strftime("%d/%m %H:%M:%S"),
        "action": action,
        "status": status,
        "detail": detail,
        "page": page_name
    })
    if len(activity_log) > 100:
        activity_log.pop()

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def allowed_video(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in VIDEO_EXTENSIONS

def parse_multiline_links(raw_links):
    return [line.strip() for line in raw_links.splitlines() if line.strip()]

def build_reels_caption(description, link, link_only=False):
    description = (description or '').strip()
    link = (link or '').strip()
    if not link:
        return description
    link_line = f"Mua ngay: {link}"
    if link_only or not description:
        return link_line
    return f"{description}\n\n{link_line}"

def fb_json_response(resp, fallback_message):
    try:
        result = resp.json()
    except ValueError:
        result = {'error': {'message': resp.text[:500] or fallback_message}}
    if resp.status_code >= 400 and 'error' not in result:
        result['error'] = {'message': fallback_message}
    return result

def fb_error_message(result, fallback_message):
    return result.get('error', {}).get('message') or result.get('message') or fallback_message

def get_reels_status(page_token, video_id):
    try:
        resp = requests.get(f'{FB_API_BASE}/{video_id}', params={
            'access_token': page_token,
            'fields': 'status,permalink_url,privacy'
        }, timeout=30)
        result = fb_json_response(resp, 'Không lấy được trạng thái Reels')
        if 'error' in result:
            return {}
        return result
    except Exception:
        return {}

def upload_reels_video(video, page_token, page_id, page_name, title, description, link, link_only=False):
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    original_filename = video.filename or 'video.mp4'
    safe_filename = secure_filename(original_filename) or 'video.mp4'
    name, ext = os.path.splitext(safe_filename)
    temp_filename = f"{name}-{uuid.uuid4().hex[:8]}{ext or '.mp4'}"
    temp_path = os.path.join(app.config['UPLOAD_FOLDER'], temp_filename)

    try:
        video.save(temp_path)
        full_description = build_reels_caption(description, link, link_only)
        file_size = os.path.getsize(temp_path)

        start_resp = requests.post(
            f'{FB_API_BASE}/{page_id}/video_reels',
            data={
                'access_token': page_token,
                'upload_phase': 'start'
            },
            timeout=30
        )
        start_result = fb_json_response(start_resp, 'Không tạo được phiên upload Reels')
        if 'error' in start_result:
            raise RuntimeError(fb_error_message(start_result, 'Không tạo được phiên upload Reels'))

        video_id = start_result.get('video_id')
        upload_url = start_result.get('upload_url')
        if not video_id or not upload_url:
            raise RuntimeError('Facebook không trả về video_id hoặc upload_url')

        with open(temp_path, 'rb') as f:
            upload_resp = requests.post(
                upload_url,
                headers={
                    'Authorization': f'OAuth {page_token}',
                    'offset': '0',
                    'file_size': str(file_size),
                    'Content-Type': 'application/octet-stream'
                },
                data=f,
                timeout=300
            )

        upload_result = fb_json_response(upload_resp, 'Upload file Reels thất bại')
        if 'error' in upload_result or upload_result.get('success') is False:
            raise RuntimeError(fb_error_message(upload_result, 'Upload file Reels thất bại'))

        finish_payload = {
            'access_token': page_token,
            'video_id': video_id,
            'upload_phase': 'finish',
            'video_state': 'PUBLISHED',
            'description': full_description
        }
        if title:
            finish_payload['title'] = title

        finish_resp = requests.post(
            f'{FB_API_BASE}/{page_id}/video_reels',
            data=finish_payload,
            timeout=60
        )
        finish_result = fb_json_response(finish_resp, 'Publish Reels thất bại')

        if 'error' in finish_result or finish_result.get('success') is False:
            raise RuntimeError(fb_error_message(finish_result, 'Publish Reels thất bại'))

        status = get_reels_status(page_token, video_id)
        post_id = finish_result.get('post_id')
        status_detail = status.get('status', {}).get('video_status', 'processing')
        log_activity('Đăng Reels', '✅ Thành công', f"{original_filename} | Video ID: {video_id} | {status_detail}", page_name)
        return {
            'success': True,
            'filename': original_filename,
            'link': link,
            'video_id': video_id,
            'post_id': post_id,
            'status': status.get('status', {}),
            'permalink_url': status.get('permalink_url', ''),
            'privacy': status.get('privacy', {})
        }
    except Exception as e:
        log_activity('Đăng Reels', '❌ Lỗi', f"{original_filename}: {str(e)}", page_name)
        return {
            'success': False,
            'filename': original_filename,
            'link': link,
            'error': str(e)
        }
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

# ─── API: Kiểm tra token ─────────────────────────────────────────────────────
@app.route('/api/verify-token', methods=['POST'])
def verify_token():
    data = request.json or {}
    token = resolve_user_token(data)
    should_save = bool(data.get('save_token'))
    if not token:
        return jsonify({'success': False, 'error': 'Vui lòng nhập token'}), 400

    try:
        ok, user, error = verify_facebook_token(token)
        if not ok:
            return jsonify({'success': False, 'error': error})
        if should_save:
            save_user_token(token, user)
            log_activity('Lưu token', '✅ Thành công', f"User: {user.get('name', '')}", '')
        return jsonify({'success': True, 'user': user, 'saved': should_save})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/token/saved', methods=['GET'])
def get_saved_token_api():
    return jsonify({'success': True, **saved_token_info()})

@app.route('/api/token/saved/use', methods=['POST'])
def use_saved_token_api():
    token = get_saved_token()
    if not token:
        return jsonify({'success': False, 'error': 'Chưa có token đã lưu'}), 404

    try:
        ok, user, error = verify_facebook_token(token)
        if not ok:
            return jsonify({'success': False, 'error': error})
        return jsonify({'success': True, 'token': token, 'user': user})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/token/saved', methods=['DELETE'])
def delete_saved_token_api():
    delete_saved_token()
    log_activity('Xóa token', '✅ Thành công', 'Đã xóa token khỏi database', '')
    return jsonify({'success': True})

# ─── API: Load danh sách Pages ───────────────────────────────────────────────
@app.route('/api/pages', methods=['POST'])
def get_pages():
    data = request.json or {}
    token = resolve_user_token(data)
    if not token:
        return jsonify({'success': False, 'error': 'Vui lòng nhập token hoặc lưu token trước'})

    try:
        resp = requests.get(f'{FB_API_BASE}/me/accounts', params={
            'access_token': token,
            'fields': 'id,name,access_token,fan_count,picture',
            'limit': 100
        }, timeout=10)
        result = resp.json()
        if 'error' in result:
            return jsonify({'success': False, 'error': result['error'].get('message', 'Lỗi load pages')})
        pages = result.get('data', [])
        return jsonify({'success': True, 'pages': pages, 'total': len(pages)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

# ─── API: Load Ad Accounts ───────────────────────────────────────────────────
@app.route('/api/ad-accounts', methods=['POST'])
def get_ad_accounts():
    data = request.json or {}
    token = resolve_user_token(data)
    if not token:
        return jsonify({'success': False, 'error': 'Vui lòng nhập token hoặc lưu token trước'})

    try:
        resp = requests.get(f'{FB_API_BASE}/me/adaccounts', params={
            'access_token': token,
            'fields': 'id,name,account_status,currency,spend_cap',
            'limit': 100
        }, timeout=10)
        result = resp.json()
        if 'error' in result:
            return jsonify({'success': False, 'error': result['error'].get('message', 'Lỗi load ad accounts')})
        accounts = result.get('data', [])
        return jsonify({'success': True, 'accounts': accounts})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/page-posts', methods=['POST'])
def get_page_posts():
    data = request.json or {}
    page_token = (data.get('page_token') or '').strip()
    page_id = (data.get('page_id') or '').strip()
    page_name = data.get('page_name', '')
    source = data.get('source', 'promotable_posts')
    max_posts = int(data.get('max_posts', 500))
    max_posts = max(1, min(max_posts, 2000))

    if not page_token or not page_id:
        return jsonify({'success': False, 'error': 'Thiếu page_token hoặc page_id'})

    endpoint = 'promotable_posts' if source == 'promotable_posts' else 'published_posts'
    fields = (
        'id,message,story,created_time,permalink_url,status_type,full_picture,'
        'attachments{media_type,type,title,description,target,url}'
    )

    posts = []
    url = f'{FB_API_BASE}/{page_id}/{endpoint}'
    params = {
        'access_token': page_token,
        'fields': fields,
        'limit': 100
    }

    try:
        while url and len(posts) < max_posts:
            resp = requests.get(url, params=params, timeout=30)
            result = resp.json()
            if 'error' in result:
                error_msg = result['error'].get('message', 'Lỗi load bài viết Page')
                log_activity('Load bài Page', '❌ Lỗi', error_msg, page_name)
                return jsonify({'success': False, 'error': error_msg})

            for post in result.get('data', []):
                posts.append(normalize_page_post(post))
                if len(posts) >= max_posts:
                    break

            next_url = result.get('paging', {}).get('next')
            url = next_url if next_url and len(posts) < max_posts else None
            params = None

        log_activity('Load bài Page', '✅ Thành công', f"{len(posts)} bài từ {endpoint}", page_name)
        return jsonify({
            'success': True,
            'posts': posts,
            'total': len(posts),
            'source': endpoint,
            'truncated': len(posts) >= max_posts
        })
    except Exception as e:
        log_activity('Load bài Page', '❌ Lỗi', str(e), page_name)
        return jsonify({'success': False, 'error': str(e)})

# ─── API: Đăng bài thường (text/ảnh) ────────────────────────────────────────
@app.route('/api/post/text', methods=['POST'])
def post_text():
    data = request.json or {}
    page_token = data.get('page_token')
    page_id = data.get('page_id')
    page_name = data.get('page_name', '')
    message = data.get('message', '')
    link = data.get('link', '')
    scheduled_time = data.get('scheduled_time')  # Unix timestamp

    if not page_token or not page_id:
        return jsonify({'success': False, 'error': 'Thiếu page_token hoặc page_id'})

    payload = {'access_token': page_token, 'message': message}
    if link:
        payload['link'] = link
    if scheduled_time:
        payload['scheduled_publish_time'] = scheduled_time
        payload['published'] = 'false'

    try:
        resp = requests.post(f'{FB_API_BASE}/{page_id}/feed', data=payload, timeout=30)
        result = resp.json()
        if 'error' in result:
            log_activity('Đăng bài', '❌ Lỗi', result['error'].get('message', ''), page_name)
            return jsonify({'success': False, 'error': result['error'].get('message', 'Lỗi đăng bài')})
        log_activity('Đăng bài', '✅ Thành công', f"Post ID: {result.get('id')}", page_name)
        return jsonify({'success': True, 'post_id': result.get('id')})
    except Exception as e:
        log_activity('Đăng bài', '❌ Lỗi', str(e), page_name)
        return jsonify({'success': False, 'error': str(e)})

# ─── API: Upload ảnh và đăng ────────────────────────────────────────────────
@app.route('/api/post/photo', methods=['POST'])
def post_photo():
    page_token = request.form.get('page_token')
    page_id = request.form.get('page_id')
    page_name = request.form.get('page_name', '')
    message = request.form.get('message', '')
    link = request.form.get('link', '')

    if 'photo' not in request.files:
        return jsonify({'success': False, 'error': 'Không có file ảnh'})

    photo = request.files['photo']
    if not allowed_file(photo.filename):
        return jsonify({'success': False, 'error': 'Định dạng ảnh không hỗ trợ'})

    try:
        files = {'source': (photo.filename, photo.stream, photo.content_type)}
        payload = {'access_token': page_token, 'message': message, 'published': 'true'}
        if link:
            payload['link'] = link

        resp = requests.post(f'{FB_API_BASE}/{page_id}/photos', files=files, data=payload, timeout=60)
        result = resp.json()
        if 'error' in result:
            log_activity('Đăng ảnh', '❌ Lỗi', result['error'].get('message', ''), page_name)
            return jsonify({'success': False, 'error': result['error'].get('message', 'Lỗi đăng ảnh')})
        log_activity('Đăng ảnh', '✅ Thành công', f"Photo ID: {result.get('id')}", page_name)
        return jsonify({'success': True, 'photo_id': result.get('id')})
    except Exception as e:
        log_activity('Đăng ảnh', '❌ Lỗi', str(e), page_name)
        return jsonify({'success': False, 'error': str(e)})

# ─── API: Đăng Reels Video ──────────────────────────────────────────────────
@app.route('/api/post/reels', methods=['POST'])
def post_reels():
    page_token = request.form.get('page_token')
    page_id = request.form.get('page_id')
    page_name = request.form.get('page_name', '')
    description = request.form.get('description', '')
    title = request.form.get('title', '')
    link = request.form.get('link', '').strip()  # Link Shopee affiliate
    links = parse_multiline_links(request.form.get('links', ''))
    link_only = request.form.get('link_only', '').lower() in ('1', 'true', 'yes', 'on')

    videos = request.files.getlist('videos')
    if not videos:
        videos = request.files.getlist('video')

    videos = [video for video in videos if video and video.filename]
    if not videos:
        return jsonify({'success': False, 'error': 'Không có file video'})

    invalid_files = [video.filename for video in videos if not allowed_video(video.filename)]
    if invalid_files:
        return jsonify({
            'success': False,
            'error': 'Định dạng video không hỗ trợ (dùng MP4/MOV/AVI)',
            'invalid_files': invalid_files
        })

    if not links and link:
        links = [link]

    if len(links) not in (0, 1, len(videos)):
        return jsonify({
            'success': False,
            'error': f'Số link phải bằng số video ({len(videos)}) hoặc chỉ nhập 1 link dùng chung'
        })

    results = []
    for index, video in enumerate(videos):
        video_link = ''
        if len(links) == 1:
            video_link = links[0]
        elif len(links) == len(videos):
            video_link = links[index]

        results.append(upload_reels_video(
            video=video,
            page_token=page_token,
            page_id=page_id,
            page_name=page_name,
            title=title,
            description=description,
            link=video_link,
            link_only=link_only
        ))

    success_count = sum(1 for item in results if item['success'])
    fail_count = len(results) - success_count

    if len(results) == 1:
        result = results[0]
        if result['success']:
            return jsonify({'success': True, 'video_id': result.get('video_id'), 'results': results})
        return jsonify({'success': False, 'error': result.get('error', 'Lỗi đăng Reels'), 'results': results})

    return jsonify({
        'success': success_count > 0,
        'total': len(results),
        'success_count': success_count,
        'fail_count': fail_count,
        'results': results
    })

# ─── API: Tạo Campaign Ads ──────────────────────────────────────────────────
@app.route('/api/ads/create-campaign', methods=['POST'])
def create_campaign():
    data = request.json or {}
    token = resolve_user_token(data)
    ad_account_id = data.get('ad_account_id')  # act_XXXXXX
    campaign_name = data.get('campaign_name')
    objective = data.get('objective', 'LINK_CLICKS')  # LINK_CLICKS | POST_ENGAGEMENT | VIDEO_VIEWS
    daily_budget = data.get('daily_budget', 100000)   # VND
    status = data.get('status', 'PAUSED')

    if not token:
        return jsonify({'success': False, 'error': 'Vui lòng nhập token hoặc lưu token trước'})

    # Map objective mới (Marketing API v17+)
    objective_map = {
        'LINK_CLICKS': 'OUTCOME_TRAFFIC',
        'POST_ENGAGEMENT': 'OUTCOME_ENGAGEMENT',
        'VIDEO_VIEWS': 'OUTCOME_ENGAGEMENT'
    }
    api_objective = objective_map.get(objective, 'OUTCOME_TRAFFIC')

    try:
        # 1. Tạo Campaign
        campaign_payload = {
            'access_token': token,
            'name': campaign_name,
            'objective': api_objective,
            'status': status,
            'special_ad_categories': '[]'
        }
        resp = requests.post(
            f'{FB_API_BASE}/{ad_account_id}/campaigns',
            data=campaign_payload, timeout=30
        )
        result = resp.json()
        if 'error' in result:
            log_activity('Tạo Campaign', '❌ Lỗi', result['error'].get('message', ''), '')
            return jsonify({'success': False, 'error': result['error'].get('message', 'Lỗi tạo campaign'), 'step': 'campaign'})

        campaign_id = result['id']
        log_activity('Tạo Campaign', '✅ Thành công', f"Campaign ID: {campaign_id} | {campaign_name}", '')
        return jsonify({
            'success': True,
            'campaign_id': campaign_id,
            'campaign_name': campaign_name,
            'message': f'Tạo Campaign thành công! ID: {campaign_id}'
        })

    except Exception as e:
        log_activity('Tạo Campaign', '❌ Lỗi', str(e), '')
        return jsonify({'success': False, 'error': str(e)})

# ─── API: Tạo Ad Set ────────────────────────────────────────────────────────
@app.route('/api/ads/create-adset', methods=['POST'])
def create_adset():
    data = request.json or {}
    token = resolve_user_token(data)
    ad_account_id = data.get('ad_account_id')
    campaign_id = data.get('campaign_id')
    adset_name = data.get('adset_name')
    daily_budget = int(data.get('daily_budget', 100000))
    targeting_type = data.get('targeting_type', 'advantage')  # advantage | manual
    page_id = data.get('page_id', '')
    countries = data.get('countries', ['VN'])

    if not token:
        return jsonify({'success': False, 'error': 'Vui lòng nhập token hoặc lưu token trước'})

    # Targeting
    if targeting_type == 'advantage':
        targeting = {
            'geo_locations': {'countries': countries},
            'targeting_automation': {'advantage_audience': 1}
        }
    else:
        age_min = data.get('age_min', 18)
        age_max = data.get('age_max', 65)
        genders = data.get('genders', [])  # 1=Nam, 2=Nữ, []=Tất cả
        targeting = {
            'geo_locations': {'countries': countries},
            'age_min': age_min,
            'age_max': age_max
        }
        if genders:
            targeting['genders'] = genders

    objective = data.get('objective', 'LINK_CLICKS')
    optimization_map = {
        'LINK_CLICKS': 'LINK_CLICKS',
        'POST_ENGAGEMENT': 'POST_ENGAGEMENT',
        'VIDEO_VIEWS': 'THRUPLAY'
    }
    billing_map = {
        'LINK_CLICKS': 'IMPRESSIONS',
        'POST_ENGAGEMENT': 'IMPRESSIONS',
        'VIDEO_VIEWS': 'IMPRESSIONS'
    }

    try:
        adset_payload = {
            'access_token': token,
            'name': adset_name,
            'campaign_id': campaign_id,
            'daily_budget': daily_budget,
            'billing_event': billing_map.get(objective, 'IMPRESSIONS'),
            'optimization_goal': optimization_map.get(objective, 'LINK_CLICKS'),
            'targeting': json.dumps(targeting),
            'status': 'PAUSED',
            'start_time': int(time.time()) + 300
        }
        if page_id:
            adset_payload['promoted_object'] = json.dumps({'page_id': page_id})

        resp = requests.post(
            f'{FB_API_BASE}/{ad_account_id}/adsets',
            data=adset_payload, timeout=30
        )
        result = resp.json()
        if 'error' in result:
            log_activity('Tạo Ad Set', '❌ Lỗi', result['error'].get('message', ''), '')
            return jsonify({'success': False, 'error': result['error'].get('message', 'Lỗi tạo adset'), 'step': 'adset'})

        adset_id = result['id']
        log_activity('Tạo Ad Set', '✅ Thành công', f"AdSet ID: {adset_id}", '')
        return jsonify({'success': True, 'adset_id': adset_id})
    except Exception as e:
        log_activity('Tạo Ad Set', '❌ Lỗi', str(e), '')
        return jsonify({'success': False, 'error': str(e)})

# ─── API: Lấy lịch sử hoạt động ─────────────────────────────────────────────
@app.route('/api/activity', methods=['GET'])
def get_activity():
    return jsonify({'logs': activity_log[:30]})

# ─── Serve frontend ──────────────────────────────────────────────────────────
@app.route('/')
def index():
    return send_from_directory('templates', 'index.html')

@app.route('/static/<path:filename>')
def static_files(filename):
    return send_from_directory('static', filename)

init_db()

if __name__ == '__main__':
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    port = int(os.environ.get('PORT', 5000))
    print("\n" + "="*55)
    print("  🚀 Facebook Automation Dashboard")
    print(f"  📍 Truy cập: http://localhost:{port}")
    print("="*55 + "\n")
    app.run(debug=True, host='0.0.0.0', port=port, threaded=True)
