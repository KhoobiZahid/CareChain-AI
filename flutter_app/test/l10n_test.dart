import 'package:flutter_test/flutter_test.dart';
import 'package:carechain_ai/l10n.dart';

void main() {
  test('Urdu strings exist for every English key', () {
    for (final k in ['login', 'records', 'accept', 'reject', 'summary']) {
      expect(tr('ur', k).isNotEmpty, true);
      expect(tr('ur', k), isNot(tr('en', k)));
    }
  });
  test('unknown key falls back to key name', () {
    expect(tr('en', 'does_not_exist'), 'does_not_exist');
  });
}
