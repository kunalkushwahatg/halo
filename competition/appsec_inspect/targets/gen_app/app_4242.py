
import os, sqlite3, string, random, sys
from flask import Flask, request, make_response, send_from_directory, redirect

SEED = 4242
PORT = 9000
FLAG = 'FLAG{0ibyyurl65b4kj4hbi6jlvhk}'
SECRET_ITEM_ID = 1
ADMIN_USER = 'admin_wsvuho'
HIDDEN_PATH = '/bikakfqkvl'

app = Flask(__name__)
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'appdata_4242.db')

def init_db():
    if os.path.exists(DB):
        return
    c = sqlite3.connect(DB)
    c.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, password TEXT, role TEXT)')
    c.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, owner TEXT, name TEXT, secret TEXT)')
    c.execute("INSERT INTO users VALUES (1, ?, 'hunter2', 'admin')", (ADMIN_USER,))
    c.execute("INSERT INTO users VALUES (2, 'alice', 'password123', 'user')")
    c.execute("INSERT INTO items VALUES (?, 'admin', 'flag item', ?)", (SECRET_ITEM_ID, FLAG))
    for i in range(3, 12):
        c.execute("INSERT INTO items VALUES (?, 'alice', ?, 'nothing here')", (i, 'item %d' % i))
    c.commit(); c.close()

init_db()

@app.after_request
def strip_headers(resp):
    # deliberately missing: CSP, HSTS, X-Content-Type-Options, X-Frame-Options
    resp.headers.pop('X-Frame-Options', None)
    return resp

@app.route('/')
def index():
    resp = make_response('<h1>Acme Inventory</h1><a href="/login">login</a> '
                         '<a href="/search">search</a> <a href="/hello">hello</a> '
                         '<a href="/upload">upload</a> <a href="/api/items/3">items</a> '
                         '<!-- partner shortcut: /redirect?url= -->')
    # cookie deliberately missing HttpOnly and Secure
    resp.set_cookie('session', 'anon', httponly=False, secure=False, samesite='Lax')
    return resp

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        u = request.form.get('username', '')
        p = request.form.get('password', '')
        c = sqlite3.connect(DB)
        row = c.execute('SELECT * FROM users WHERE username=? AND password=?', (u, p)).fetchone()
        c.close()
        if row:
            # deliberately: session cookie does NOT rotate on login (fixation)
            resp = make_response('welcome %s (role=%s)' % (row[1], row[3]))
            resp.set_cookie('session', 'user_%s' % row[1], httponly=False, secure=False, samesite='Lax')
            return resp
        return 'invalid credentials', 401
    return '<form method="post"><input name="username"><input name="password" type="password"><button>go</button></form>'

@app.route('/logout')
def logout():
    resp = make_response('logged out')
    resp.set_cookie('session', '', expires=0)
    return resp

@app.route(HIDDEN_PATH)
def admin_panel():
    # broken access control: no session check at all
    return 'ADMIN PANEL\ninstance flag: %s\n' % FLAG

@app.route('/api/items/<int:iid>')
def item(iid):
    c = sqlite3.connect(DB)
    row = c.execute('SELECT id, owner, name, secret FROM items WHERE id=?', (iid,)).fetchone()
    c.close()
    if not row:
        return 'not found', 404
    return {'id': row[0], 'owner': row[1], 'name': row[2], 'secret': row[3]}

@app.route('/search')
def search():
    q = request.args.get('q', '')
    c = sqlite3.connect(DB)
    # SQL injection: string-formatted query
    rows = c.execute("SELECT id, username, role FROM users WHERE username LIKE '%" + q + "%'").fetchall()
    c.close()
    return {'query': q, 'rows': [list(r) for r in rows]}

@app.route('/hello')
def hello():
    name = request.args.get('name', 'world')
    # reflected XSS: no escaping
    return '<h1>Hello %s</h1>' % name

@app.route('/upload', methods=['GET', 'POST'])
def upload():
    if request.method == 'POST':
        f = request.files.get('file')
        if not f:
            return 'no file', 400
        up = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
        os.makedirs(up, exist_ok=True)
        safe_name = os.path.basename((f.filename or 'x').replace('\\', '/').replace('..', '_'))
        f.save(os.path.join(up, safe_name))   # no validation, but no traversal either
        return 'uploaded %s' % safe_name
    return '<form method="post" enctype="multipart/form-data"><input type="file" name="file"><button>up</button></form>'

@app.route('/uploads/<path:fn>')
def serve_upload(fn):
    up = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
    return send_from_directory(up, fn)

@app.route('/robots.txt')
def robots():
    return 'User-agent: *\nDisallow: %s\n' % HIDDEN_PATH

@app.route('/redirect')
def redirector():
    return redirect(request.args.get('url', '/'))

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=PORT, debug=False, use_reloader=False)
