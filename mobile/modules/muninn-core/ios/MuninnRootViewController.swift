// Root view controller that lets JS hide the status bar (black-screen mode).
// React Native's StatusBar records its state in RCTStatusBarAppearance and asks the root
// view controller to re-read it. Expo's default root is a plain UIViewController that
// ignores that state, and the app-level UIApplication setter RN falls back on (with
// UIViewControllerBasedStatusBarAppearance = NO) is a no-op for apps built with the
// iOS 27 SDK, so the bar stayed visible. This root answers like RN's own default root.
import ExpoModulesCore
import React
import UIKit

public class MuninnReactDelegateHandler: ExpoReactDelegateHandler {
  public override func createRootViewController() -> UIViewController? {
    return MuninnRootViewController()
  }
}

final class MuninnRootViewController: UIViewController {
  override var prefersStatusBarHidden: Bool { RCTStatusBarAppearance.hidden }
  override var preferredStatusBarStyle: UIStatusBarStyle { RCTStatusBarAppearance.style }
  override var preferredStatusBarUpdateAnimation: UIStatusBarAnimation { RCTStatusBarAppearance.updateAnimation }
}
