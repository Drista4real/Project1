import 'package:flutter/material.dart';
import 'package:project_one/app/widgets/section_app_bar.dart';
import 'package:project_one/app/widgets/app_screen_navigation.dart';
import 'package:project_one/features/community/data/community_repository.dart';
import 'package:project_one/features/community/widgets/community_feed_view.dart';
import 'package:project_one/features/plan/data/budget_plan_repository.dart';
import 'package:project_one/features/profile/user_profile_notifier.dart';

/// Community social feed screen shown on tab index 2 (`/community`).
class CommunityScreen extends StatelessWidget {
  const CommunityScreen({
    super.key,
    this.communityRepository,
    this.planRepository,
    this.profileNotifier,
  });

  final CommunityRepository? communityRepository;
  final BudgetPlanRepository? planRepository;
  final UserProfileNotifier? profileNotifier;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: sectionAppBar(context, 'Cộng đồng'),
      body: CommunityFeedView(
        communityRepository: communityRepository,
        planRepository: planRepository,
        profileNotifier: profileNotifier,
      ),
      bottomNavigationBar: const AppScreenNavigation(selectedIndex: 2),
    );
  }
}
