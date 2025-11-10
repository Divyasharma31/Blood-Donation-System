from flask import Flask, request, render_template, session, redirect, url_for, flash
from flask_mysqldb import MySQL
from flask_mail import Mail, Message
from geopy.distance import geodesic
import MySQLdb.cursors
from dotenv import load_dotenv
import os

load_dotenv()


app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY')

app.config['MYSQL_HOST'] = os.getenv('MYSQL_HOST')
app.config['MYSQL_USER'] = os.getenv('MYSQL_USER')
app.config['MYSQL_PASSWORD'] = os.getenv('MYSQL_PASSWORD')
app.config['MYSQL_DB'] = os.getenv('MYSQL_DB')
mysql = MySQL(app)

app.config['MAIL_SERVER'] = os.getenv('MAIL_SERVER')
app.config['MAIL_PORT'] = int(os.getenv('MAIL_PORT'))
app.config['MAIL_USE_TLS'] = os.getenv('MAIL_USE_TLS') == 'True'
app.config['MAIL_USERNAME'] = os.getenv('MAIL_USERNAME')
app.config['MAIL_PASSWORD'] = os.getenv('MAIL_PASSWORD')
mail = Mail(app)


def log_action(user_id, action, details=""):
    cur = mysql.connection.cursor()
    try:
        cur.execute("INSERT INTO AuditLogs (user_id, action, details) VALUES (%s, %s, %s)", (user_id, action, details))
        mysql.connection.commit()
    except Exception as e:
        print(f"Audit log failed: {e}")
    finally:
        cur.close()

@app.route('/', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        role = request.form['role']
        table = 'Donors' if role == 'donor' else 'Hospitals'
        cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
        cur.execute(f"SELECT * FROM {table} WHERE email = %s AND password = %s", (email, password))
        user = cur.fetchone()
        cur.close()
        if user:
            session['loggedin'] = True
            session['id'] = user['id']
            session['email'] = user['email']
            session['role'] = role
            log_action(session['id'], 'Login', f'User {email} logged in')
            flash('Login successful!')
            return redirect('/dashboard')
        flash('Invalid email or password!')
    return render_template('login.html')

@app.route('/dashboard')
def dashboard():
    if 'loggedin' not in session:
        return redirect('/')
    return redirect('/donor' if session['role'] == 'donor' else '/hospital')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        password = request.form['password']
        blood_type = request.form['blood_type']
        latitude = request.form['latitude']
        longitude = request.form['longitude']
        cur = mysql.connection.cursor()
        try:
            cur.execute("INSERT INTO Donors (name, email, password, blood_type, latitude, longitude) VALUES (%s, %s, %s, %s, %s, %s)", (name, email, password, blood_type, latitude, longitude))
            mysql.connection.commit()
            flash("Donor registered! Please login.")
            return redirect('/')
        except:
            flash("Email already exists!")
            return redirect('/register')
        finally:
            cur.close()
    return render_template('register.html')

@app.route('/hospital_register', methods=['GET', 'POST'])
def hospital_register():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        password = request.form['password']
        latitude = request.form['latitude']
        longitude = request.form['longitude']
        cur = mysql.connection.cursor()
        try:
            cur.execute("INSERT INTO Hospitals (name, email, password, latitude, longitude) VALUES (%s, %s, %s, %s, %s)", (name, email, password, latitude, longitude))
            mysql.connection.commit()
            flash("Hospital registered! Please login.")
            return redirect('/')
        except:
            flash("Email already exists!")
            return redirect('/hospital_register')
        finally:
            cur.close()
    return render_template('hospital_register.html')

@app.route('/donor')
def donor_portal():
    if session.get('role') != 'donor':
        return redirect('/')
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    cur.execute("SELECT blood_type, latitude, longitude FROM Donors WHERE id=%s", (session['id'],))
    donor = cur.fetchone()
    requests = []
    if donor and donor['latitude']:
        cur.execute("""
            SELECT h.id AS hospital_id, h.name, r.blood_type, r.quantity, h.latitude, h.longitude
            FROM Requests r JOIN Hospitals h ON r.hospital_id = h.id
            WHERE r.status = 'Pending' AND r.blood_type = %s
        """, (donor['blood_type'],))
        all_requests = cur.fetchall()
        donor_loc = (donor['latitude'], donor['longitude'])
        nearby = []
        for r in all_requests:
            dist = geodesic(donor_loc, (r['latitude'], r['longitude'])).km
            if dist <= 50:
                r['distance'] = round(dist, 2)
                nearby.append(r)
        requests = sorted(nearby, key=lambda x: x['distance'])
    cur.close()
    return render_template('donor_portal.html', requests=requests)

@app.route('/hospital', methods=['GET', 'POST'])
def hospital_portal():
    if session.get('role') != 'hospital':
        return redirect('/')
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    selected_blood_types = request.form.getlist('blood_type') or ['O+', 'O-']
    radius_km = float(request.form.get('radius', 50))
    cur.execute("SELECT latitude, longitude FROM Hospitals WHERE id = %s", (session['id'],))
    hospital = cur.fetchone()
    hospital_loc = (hospital['latitude'], hospital['longitude'])
    format_strings = ','.join(['%s'] * len(selected_blood_types))
    sql = f"""
        SELECT d.id, d.name, d.email, d.blood_type,
               (6371 * acos(cos(radians(%s)) * cos(radians(d.latitude)) *
               cos(radians(d.longitude) - radians(%s)) +
               sin(radians(%s)) * sin(radians(d.latitude)))) AS distance_km
        FROM Donors d
        WHERE d.blood_type IN ({format_strings})
          AND (d.last_donation_date IS NULL OR DATEDIFF(CURDATE(), d.last_donation_date) > 90)
        HAVING distance_km <= %s
        ORDER BY distance_km
    """
    params = [hospital_loc[0], hospital_loc[1], hospital_loc[0]] + selected_blood_types + [radius_km]
    cur.execute(sql, tuple(params))
    donors = cur.fetchall()
    cur.execute("SELECT blood_type, units FROM BloodStock WHERE hospital_id = %s", (session['id'],))
    blood_stock = cur.fetchall()
    cur.close()
    return render_template('hospital_portal.html', donors=donors, blood_stock=blood_stock, selected_blood_types=selected_blood_types, radius_km=radius_km)

@app.route('/donate', methods=['POST'])
def donate():
    if session.get('role') != 'donor':
        return "Unauthorized", 401
    hospital_id = request.form['hospital_id']
    cur = mysql.connection.cursor()
    cur.execute("INSERT INTO Donations (donor_id, hospital_id, blood_type, donation_date) SELECT id, %s, blood_type, CURDATE() FROM Donors WHERE id = %s",
                (hospital_id, session['id']))
    cur.execute("UPDATE Donors SET last_donation_date = CURDATE() WHERE id = %s", (session['id'],))
    mysql.connection.commit()
    cur.close()
    log_action(session['id'], "Donation", f"Donated blood to hospital ID {hospital_id}")
    msg = Message("Donation Confirmed!", sender=app.config['MAIL_USERNAME'], recipients=[session['email']])
    msg.body = f"Thank you for donating to hospital ID {hospital_id}!"
    try:
        mail.send(msg)
        flash("Donation recorded! Email sent.")
    except:
        flash("Donation recorded! (Email failed)")
    return redirect('/donor')

@app.route('/logout')
def logout():
    session.clear()
    return redirect('/')

ADMIN_EMAIL = "admin@bdms.com"
ADMIN_PASSWORD = "admin123"

@app.route('/admin', methods=['GET', 'POST'])
def admin():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        if email == ADMIN_EMAIL and password == ADMIN_PASSWORD:
            session['admin'] = True
            flash("Admin login successful!")
            return redirect('/admin_dashboard')
        flash("Invalid admin credentials!")
    if not session.get('admin'):
        return render_template('admin_login.html')
    return redirect('/admin_dashboard')

@app.route('/admin_dashboard')
def admin_dashboard():
    if not session.get('admin'):
        return redirect('/admin')
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    cur.execute("SELECT COUNT(*) as donors FROM Donors")
    donors = cur.fetchone()['donors']
    cur.execute("SELECT COUNT(*) as hospitals FROM Hospitals")
    hospitals = cur.fetchone()['hospitals']
    cur.execute("SELECT COUNT(*) as donations FROM Donations")
    donations = cur.fetchone()['donations']
    cur.execute("SELECT COUNT(*) as requests FROM Requests WHERE status='Pending'")
    requests = cur.fetchone()['requests']
    cur.execute("""
        SELECT d.name AS donor_name, h.name AS hospital_name, don.blood_type, don.donation_date
        FROM Donations don
        JOIN Donors d ON don.donor_id = d.id
        JOIN Hospitals h ON don.hospital_id = h.id
        ORDER BY don.donation_date DESC LIMIT 10
    """)
    recent_donations = cur.fetchall()
    cur.close()
    stats = {'donors': donors, 'hospitals': hospitals, 'donations': donations, 'requests': requests}
    return render_template('admin.html', stats=stats, recent_donations=recent_donations)

@app.route('/admin/requests', methods=['GET', 'POST'])
def admin_requests():
    if not session.get('admin'):
        return redirect('/admin')
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    if request.method == 'POST':
        request_id = request.form['request_id']
        action = request.form['action']
        new_status = 'Fulfilled' if action == 'approve' else 'Cancelled'
        cur.execute("UPDATE Requests SET status=%s WHERE id=%s", (new_status, request_id))
        mysql.connection.commit()
        log_action(session['id'], f"Request {new_status}", f"Request ID: {request_id} set to {new_status}")
    cur.execute("""
        SELECT r.id, h.name AS hospital_name, r.blood_type, r.quantity, r.request_date
        FROM Requests r JOIN Hospitals h ON r.hospital_id = h.id
        WHERE r.status = 'Pending'
    """)
    pending_requests = cur.fetchall()
    cur.close()
    return render_template('admin_requests.html', requests=pending_requests)

@app.route('/request_blood', methods=['GET', 'POST'])
def request_blood():
    if session.get('role') != 'hospital':
        return redirect('/')
    if request.method == 'POST':
        blood_type = request.form['blood_type']
        quantity = request.form['quantity']
        cur = mysql.connection.cursor()
        cur.execute("INSERT INTO Requests (hospital_id, blood_type, quantity) VALUES (%s, %s, %s)", (session['id'], blood_type, quantity))
        mysql.connection.commit()
        cur.close()
        log_action(session['id'], "Blood Request", f"Requested {quantity} units of {blood_type}")
        flash("Blood request submitted successfully!")
        return redirect('/hospital')
    return render_template('request_blood.html')

@app.route('/admin_logout')
def admin_logout():
    session.pop('admin', None)
    return redirect('/')

@app.route('/admin/audit_logs')
def audit_logs():
    if not session.get('admin'):
        return redirect('/admin')
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    cur.execute("""
        SELECT al.*, d.name AS user_name
        FROM AuditLogs al
        LEFT JOIN Donors d ON al.user_id = d.id
        ORDER BY al.timestamp DESC
        LIMIT 50
    """)
    logs = cur.fetchall()
    cur.close()
    return render_template('audit_logs.html', logs=logs)


if __name__ == '__main__':
    app.run(debug=True, host='127.0.0.1', port=5000)
