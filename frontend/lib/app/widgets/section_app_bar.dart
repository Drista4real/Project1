import 'package:flutter/material.dart';
import 'package:project_one/app/widgets/app_profile_button.dart';
import 'package:project_one/shared/widgets/kakeibo_logo.dart';

/// Shared branding and profile action on the ledger and community tabs.
AppBar sectionAppBar(BuildContext context, String subtitle) {
  final scheme = Theme.of(context).colorScheme;
  return AppBar(
    automaticallyImplyLeading: false,
    title: Row(
      children: [
        Container(
          padding: const EdgeInsets.all(8),
          decoration: BoxDecoration(
            color: scheme.primaryContainer,
            borderRadius: BorderRadius.circular(12),
          ),
          child: const KakeiboLogo(size: 26),
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'Kakeibo Zen',
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontWeight: FontWeight.bold,
                  fontSize: 18,
                  color: scheme.primary,
                ),
              ),
              Text(
                subtitle,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant),
              ),
            ],
          ),
        ),
      ],
    ),
    actions: const [AppProfileButton()],
  );
}
