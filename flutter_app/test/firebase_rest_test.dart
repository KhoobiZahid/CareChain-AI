import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:carechain_ai/firebase_rest.dart';

void main() {
  test('signIn parses a session', () async {
    final c = MockClient((req) async {
      expect(
        req.url.toString(),
        contains('accounts:signInWithPassword?key=KEY'),
      );
      return http.Response(
        jsonEncode({
          'idToken': 'ID',
          'refreshToken': 'RT',
          'expiresIn': '3600',
          'localId': 'uid1',
        }),
        200,
      );
    });
    final s = await FirebaseAuthRest('KEY', client: c).signIn('a@b.org', 'pw');
    expect(s.idToken, 'ID');
    expect(s.uid, 'uid1');
    expect(s.nearExpiry, false);
  });

  test('error codes are mapped to friendly messages', () async {
    final c = MockClient(
      (_) async => http.Response(
        jsonEncode({
          'error': {'message': 'EMAIL_EXISTS'},
        }),
        400,
      ),
    );
    expect(
      () => FirebaseAuthRest('KEY', client: c).signUp('a@b.org', 'pw'),
      throwsA(
        isA<FirebaseAuthException>().having(
          (e) => e.message,
          'message',
          contains('already exists'),
        ),
      ),
    );
    expect(
      friendlyFirebaseError('INVALID_LOGIN_CREDENTIALS'),
      'Incorrect e-mail or password.',
    );
    expect(
      friendlyFirebaseError(
        'WEAK_PASSWORD : Password should be at least 6 characters',
      ),
      'Password is too weak.',
    );
  });

  test('network failure becomes a clear error, not a crash', () async {
    final c = MockClient((_) async => throw Exception('offline'));
    expect(
      () => FirebaseAuthRest('KEY', client: c).signIn('a@b.org', 'pw'),
      throwsA(
        isA<FirebaseAuthException>().having((e) => e.code, 'code', 'NETWORK'),
      ),
    );
  });

  test('refresh uses the form-encoded securetoken endpoint', () async {
    final c = MockClient((req) async {
      expect(req.url.host, 'securetoken.googleapis.com');
      expect(req.body, contains('grant_type=refresh_token'));
      return http.Response(
        jsonEncode({
          'id_token': 'NEW',
          'refresh_token': 'RT2',
          'expires_in': '3600',
          'user_id': 'uid1',
        }),
        200,
      );
    });
    final s = await FirebaseAuthRest('KEY', client: c).refresh('RT');
    expect(s.idToken, 'NEW');
  });
}
