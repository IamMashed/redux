"""
Create and fill an empty development database.

    python dev_db.py

The migrations cannot build a database from nothing: several of them alter tables
(property_original, sale, helper.*) that were created by hand. So the tables are
created from the models, marked as being at the latest migration, and filled with
the lookup rows plus the 16 sample properties. `flask db migrate` / `flask db upgrade`
work normally from there.
"""
import re
import sys
from pathlib import Path

from flask_migrate import stamp
from flask_security.utils import hash_password
from pyproj import Transformer

import config
from app import create_app
from app.database import db
from app.database.models import Role, Sale, User
from app.rules.models import InventoryRules, PropertiesRules, SelectionRules
from app.settings.models import AssessmentDate

SAMPLES = Path(config.APP_ROOT).resolve().parent / 'sample_database'
SAMPLE_DUMP = SAMPLES / '1989605dfa71f1acf621fc707e3a9d4ec33a76f1.sql'


def read_copy_block(table):
    """Rows of one COPY block of the 2019 sample dump, as dictionaries."""
    match = re.search(r'^COPY public\.%s \((.*?)\) FROM stdin;\n(.*?)^\\\.$' % table,
                      SAMPLE_DUMP.read_text(), re.M | re.S)
    columns = match.group(1).split(', ')
    return [{c: None if v == r'\N' else v for c, v in zip(columns, line.split('\t'))}
            for line in match.group(2).splitlines()]


def insert_common_columns(table_name, rows):
    """Insert the columns that still exist in the current table."""
    table = db.metadata.tables[table_name]
    for row in rows:
        row = {k: v for k, v in row.items() if k in table.c and v not in (None, '')}
        names = ', '.join(row)
        params = ', '.join(':' + k for k in row)
        db.session.execute('INSERT INTO %s (%s) VALUES (%s)' % (table_name, names, params), row)
    db.session.execute("SELECT setval(pg_get_serial_sequence('%s', 'id'), (SELECT max(id) FROM %s))"
                       % (table_name, table_name))


def add_made_up_cma_data(properties):
    """
    A rule set and one sale per house. The sample dump has neither, and a CMA needs both.
    These numbers are invented: they make the feature run, the results mean nothing.
    """
    db.session.add(PropertiesRules(
        rule_name='Development sample', cost_of_sale=0, water=0,
        selection_rules=SelectionRules(proximity_range=1, sale_date_from='2019-01-01', sale_date_to='2019-12-31'),
        inventory_rules=[InventoryRules(price_start=0, price_end=100000000, full_bath=10000, half_bath=5000,
                                        gla_sqft=50, lot_sqft=1, garage=5000)]))
    for n, row in enumerate(p for p in properties if p['gla_sqft'] not in (None, '')):
        db.session.add(Sale(property_id=row['id'], price=int(row['gla_sqft']) * 250,
                            date='2019-%02d-15' % (n % 11 + 1), arms_length=True))
    db.session.flush()


def main():
    app = create_app()
    with app.app_context():
        host = config.POSTGRES_HOST or ''
        if not host.startswith(('127.0.0.1', 'localhost')):
            sys.exit('Refusing to run: POSTGRES_HOST is %s, not this machine.' % host)

        for extension in ('postgis', 'pg_trgm'):
            db.session.execute('CREATE EXTENSION IF NOT EXISTS ' + extension)
        db.session.commit()
        db.create_all()
        if User.query.first():
            sys.exit('This database already has users, nothing to do.')

        Role.insert_roles()
        with db.engine.begin() as connection:
            connection.connection.cursor().execute((SAMPLES / 'dev_reference_data.sql').read_text())

        properties = read_copy_block('property')
        # The dump keeps New York state plane feet (x, y) in latitude / longitude.
        to_degrees = Transformer.from_crs('EPSG:2263', 'EPSG:4326', always_xy=True)
        for row in properties:
            row['address'] = ' '.join(row['address'].split())
            # Column added after the dump was taken; search only shows type 1 (residential).
            row['property_class_type'] = 1
            row['longitude'], row['latitude'] = to_degrees.transform(float(row['latitude']), float(row['longitude']))
        insert_common_columns('property', properties)
        insert_common_columns('property_original', properties)
        for table_name in ('property', 'property_original'):
            db.session.execute('UPDATE %s SET geo = ST_MakePoint(longitude, latitude)' % table_name)

        assessment_date = AssessmentDate(county='nassau', assessment_type=1, assessment_name='Final 20 (sample)',
                                         valuation_date='2019-12-15', tax_year=2020)
        db.session.add(assessment_date)
        db.session.flush()
        ids = {p['apn']: p['id'] for p in properties}
        insert_common_columns('assessment', [
            dict(a, property_id=ids[a['apn']], assessment_id=assessment_date.id, assessment_value=a['value'])
            for a in read_copy_block('assessment') if a['apn'] in ids])

        add_made_up_cma_data(properties)

        db.session.add(User(username='admin', email='admin@example.com', password=hash_password('admin'),
                            role_id=Role.query.filter_by(name=config.ROLE_ADMIN).one().id, active=True))
        db.session.commit()
        stamp(revision='heads')
    print('Database ready. Log in as admin / admin.')


if __name__ == '__main__':
    main()
