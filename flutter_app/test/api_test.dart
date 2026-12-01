import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:carechain_ai/api.dart';
import 'package:carechain_ai/store.dart';

http.Response js(Object o, [int code = 200]) => http.Response(
  jsonEncode(o),
  code,
  headers: {'content-type': 'application/json'},
);
final fbCfg = {
  'auth_mode': 'both',
  'local_enabled': true,
  'firebase_enabled': true,
  'firebase': {'project_id': 'p', 'api_key': 'K'},
};
final patient = {'id': 1, 'role': 'patient', 'language': 'en'};

void main() {
  test('local login stores the token and sends it on later calls', () async {
    String? auth;
    final api = Api(
      client: MockClient((req) async {
        if (req.url.path == '/auth/login')
          return js({'token': 'T1', 'user': patient});
        auth = req.headers['Authorization'];
        return js([]);
      }),
      store: MemoryStore(),
    );
    await api.loginLocal('a@b.org', 'StrongPass123');
    await api.get('/documents');
    expect(api.isSignedIn, true);
    expect(auth, 'Bearer T1');
  });

  test(
    'server error detail and unreachable server are surfaced clearly',
    () async {
      var api = Api(
        client: MockClient(
          (_) async => js({'detail': 'Incorrect email or password'}, 401),
        ),
        store: MemoryStore(),
      );
      expect(
        () => api.loginLocal('a', 'b'),
        throwsA(
          isA<ApiException>().having(
            (e) => e.message,
            'message',
            'Incorrect email or password',
          ),
        ),
      );
      api = Api(
        client: MockClient((_) async => throw Exception('socket')),
        store: MemoryStore(),
      );
      expect(
        () => api.get('/x'),
        throwsA(
          isA<ApiException>().having(
            (e) => e.message,
            'message',
            contains('Cannot reach the server'),
          ),
        ),
      );
    },
  );

  test('Firebase mode needs a web key served by the backend', () async {
    var api = Api(
      client: MockClient((_) async => js(fbCfg)),
      store: MemoryStore(),
    );
    await api.loadConfig();
    expect(api.firebaseEnabled && api.firebase != null, true);
    api = Api(
      client: MockClient(
        (_) async => js({
          'local_enabled': true,
          'firebase_enabled': true,
          'firebase': {'project_id': 'p', 'api_key': ''},
        }),
      ),
      store: MemoryStore(),
    );
    await api.loadConfig();
    expect(api.firebase, isNull);
  });

  test('Firebase account without profile -> needsProfile, then completeProfile signs in', () async {
    var registered = false;
    final api = Api(
      client: MockClient((req) async {
        if (req.url.path == '/auth/config') return js(fbCfg);
        if (req.url.host == 'identitytoolkit.googleapis.com') {
          return js({
            'idToken': 'FB1',
            'refreshToken': 'RT',
            'expiresIn': '3600',
            'localId': 'u1',
          });
        }
        if (req.url.path == '/auth/me')
          return registered
              ? js(patient)
              : js({'detail': 'profile_missing'}, 403);
        if (req.url.path == '/auth/firebase/register') {
          expect(req.headers['Authorization'], 'Bearer FB1');
          registered = true;
          return js({'user': patient, 'created': true}, 201);
        }
        return js({});
      }),
      store: MemoryStore(),
    );
    await api.loadConfig();
    await api.loginFirebase('a@b.org', 'StrongPass123');
    expect(api.needsProfile && !api.isSignedIn, true);
    await api.completeProfile({'full_name': 'Ayesha Khan', 'role': 'patient'});
    expect(api.isSignedIn && !api.needsProfile, true);
  });

  test('failed profile step after Firebase sign-up never creates a duplicate Firebase account', () async {
    var signUps = 0;
    var backendUp = false;
    final api = Api(
      client: MockClient((req) async {
        if (req.url.path == '/auth/config') return js(fbCfg);
        if (req.url.path.endsWith('accounts:signUp')) {
          signUps++;
          return js({
            'idToken': 'FB2',
            'refreshToken': 'RT2',
            'expiresIn': '3600',
            'localId': 'u2',
          });
        }
        if (req.url.path.endsWith('accounts:sendOobCode')) return js({});
        if (req.url.path == '/auth/firebase/register') {
          if (!backendUp) throw Exception('offline');
          return js({'user': patient}, 201);
        }
        return js({});
      }),
      store: MemoryStore(),
    );
    await api.loadConfig();
    await expectLater(
      api.registerFirebase('n@b.org', 'StrongPass123', {
        'full_name': 'New One',
        'role': 'patient',
      }),
      throwsA(isA<ApiException>()),
    );
    expect(api.needsProfile && !api.isSignedIn && signUps == 1, true);
    backendUp = true;
    await api.completeProfile({'full_name': 'New One', 'role': 'patient'});
    expect(api.isSignedIn && signUps == 1, true);
  });

  test('near-expiry Firebase ID token is refreshed before the call', () async {
    var refreshed = 0;
    String? seen;
    final api = Api(
      client: MockClient((req) async {
        if (req.url.path == '/auth/config') return js(fbCfg);
        if (req.url.host == 'identitytoolkit.googleapis.com') {
          return js({
            'idToken': 'OLD',
            'refreshToken': 'RT',
            'expiresIn': '30',
            'localId': 'u1',
          });
        }
        if (req.url.host == 'securetoken.googleapis.com') {
          refreshed++;
          return js({
            'id_token': 'NEWTOK',
            'refresh_token': 'RT3',
            'expires_in': '3600',
            'user_id': 'u1',
          });
        }
        if (req.url.path == '/auth/me') {
          seen = req.headers['Authorization'];
          return js(patient);
        }
        return js([]);
      }),
      store: MemoryStore(),
    );
    await api.loadConfig();
    await api.loginFirebase('a@b.org', 'StrongPass123');
    expect(refreshed >= 1 && seen == 'Bearer NEWTOK', true);
  });

  test('a 401 clears the session; upload is multipart bytes; stored refresh token restores the session', () async {
    var api = Api(
      client: MockClient((req) async {
        if (req.url.path == '/auth/login')
          return js({'token': 'T', 'user': patient});
        return js({'detail': 'Invalid or expired token'}, 401);
      }),
      store: MemoryStore(),
    );
    await api.loginLocal('a@b.org', 'x');
    await expectLater(api.get('/documents'), throwsA(isA<ApiException>()));
    await Future.delayed(const Duration(milliseconds: 20));
    expect(api.isSignedIn, false);

    String? ct;
    api = Api(
      client: MockClient((req) async {
        ct = req.headers['content-type'];
        return js({'id': 5, 'status': 'processing'}, 202);
      }),
      store: MemoryStore(),
    );
    final r = await api.upload(Uint8List.fromList([1, 2, 3]), 'x.pdf');
    expect(r['id'], 5);
    expect(ct, contains('multipart/form-data'));

    final st = MemoryStore();
    await st.write('fbRefresh', 'RTSAVED');
    api = Api(
      client: MockClient((req) async {
        if (req.url.path == '/auth/config') return js(fbCfg);
        if (req.url.host == 'securetoken.googleapis.com') {
          return js({
            'id_token': 'RESTORED',
            'refresh_token': 'RTSAVED',
            'expires_in': '3600',
            'user_id': 'u1',
          });
        }
        if (req.url.path == '/auth/me') return js(patient);
        return js({});
      }),
      store: st,
    );
    await api.load();
    expect(api.isSignedIn, true);
  });

  test('notifications: badge, mark read, mark all, delete, offline poll', () async {
    var unreadOnServer = 2;
    var offline = false;
    final seen = <String>[];
    final api = Api(
      client: MockClient((req) async {
        seen.add(
          '${req.method} ${req.url.path}${req.url.query.isEmpty ? '' : '?${req.url.query}'}',
        );
        if (req.url.path == '/auth/login')
          return js({'token': 'T', 'user': patient});
        if (offline) throw Exception('offline');
        if (req.url.path == '/notifications' && req.method == 'GET') {
          return js({
            'unread': unreadOnServer,
            'items': [
              {
                'id': 2,
                'type': 'access_requested',
                'title': 'New access request',
                'body': 'Dr X asked',
                'data': {'request_id': 4},
                'created_at': '2026-01-01T10:00:00Z',
                'read': false,
              },
            ],
          });
        }
        if (req.url.path == '/notifications/unread-count')
          return js({'unread': unreadOnServer});
        if (req.url.path == '/notifications/2/read') {
          unreadOnServer = 1;
          return js({'id': 2, 'read': true, 'unread': 1});
        }
        if (req.url.path == '/notifications/read-all') {
          unreadOnServer = 0;
          return js({'marked': 1, 'unread': 0});
        }
        if (req.url.path == '/notifications/1' && req.method == 'DELETE')
          return http.Response('', 204);
        return js({});
      }),
      store: MemoryStore(),
    );
    await api.refreshUnread();
    expect(api.unread, 0); // signed out: no request
    await api.loginLocal('a@b.org', 'StrongPass123');
    await api.refreshUnread();
    expect(api.unread, 2);
    final d = await api.fetchNotifications(unreadOnly: true);
    expect((d['items'] as List).length, 1);
    expect(seen.last, 'GET /notifications?unread_only=true');
    await api.markNotificationRead(2);
    expect(api.unread, 1);
    offline = true;
    await api.refreshUnread(); // must not throw
    expect(api.unread, 1);
    offline = false;
    await api.deleteNotification(1);
    expect(seen.last, 'DELETE /notifications/1');
    await api.markAllNotificationsRead();
    expect(api.unread, 0);
    await api.logout();
    expect(api.unread, 0);
  });
}
