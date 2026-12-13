import { Modal, Pressable, Text, View, useWindowDimensions } from "react-native";

import { MuninnPreviewView, type StatusEvent } from "../../modules/muninn-core/src";
import { reportActivity } from "./BlackScreen";
import { Icon } from "./Icon";
import { t } from "./i18n";
import { useTheme } from "./theme";

/** Fixed preview box: the 4:3 sensor aspect, rotated for portrait (3:4). Formats with
 *  another aspect (16:9) sit inside it with black bars, so the layout never moves.
 *  `compact` (portrait only): a 4:3 box with the 3:4 video letterboxed inside, like a
 *  video player's small mode, so more of the controls fit on screen. */
export function previewAspect(landscape: boolean, compact = false): number {
  return landscape || compact ? 4 / 3 : 3 / 4;
}

/** `video` false leaves the native view out (nothing is being drawn into it). `paused`
 *  covers the picture with a "tap to resume" panel: the camera was stopped to save power. */
export function Preview({ status, width, height, onFullscreen, fullscreen, compact, onToggleCompact, video = true, paused, onResume }: {
  status: StatusEvent | null; landscape?: boolean; width: number; height: number;
  onFullscreen?: () => void; fullscreen?: boolean; compact?: boolean; onToggleCompact?: () => void;
  video?: boolean; paused?: boolean; onResume?: () => void;
}) {
  const { S, C } = useTheme();
  const overlayFg = S.overlayText.color as string;
  return (
    <View style={[S.preview, { width, height }]}>
      {video ? <MuninnPreviewView style={{ flex: 1 }} /> : <View style={{ flex: 1 }} />}
      {paused ? (
        <Pressable onPress={onResume} accessibilityRole="button" accessibilityLabel={t("preview.paused")}
          style={{ position: "absolute", top: 0, left: 0, right: 0, bottom: 0, backgroundColor: C.previewBg,
            alignItems: "center", justifyContent: "center", gap: 8, padding: 16 }}>
          <Icon name="eye.slash" size={22} color={overlayFg} />
          <Text style={[S.overlayText, { textAlign: "center" }]}>{t("preview.paused")}</Text>
        </Pressable>
      ) : null}
      <View style={S.overlay}>
        {onToggleCompact ? (
          <Pressable onPress={onToggleCompact} hitSlop={10} style={{ flexDirection: "row", alignItems: "center", gap: 4 }}>
            <Icon name={compact ? "rectangle.expand.vertical" : "rectangle.compress.vertical"} size={13} color={overlayFg} />
            <Text style={[S.overlayText, { fontWeight: "700" }]}>{compact ? t("preview.tall") : t("preview.compact")}</Text>
          </Pressable>
        ) : null}
        {onFullscreen ? (
          <Pressable onPress={onFullscreen} hitSlop={10} style={{ flexDirection: "row", alignItems: "center", gap: 4 }}>
            <Icon name={fullscreen ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right"} size={13} color={overlayFg} />
            <Text style={[S.overlayText, { fontWeight: "700" }]}>{fullscreen ? t("exit.fullscreen") : t("fullscreen")}</Text>
          </Pressable>
        ) : null}
      </View>
    </View>
  );
}

/** Full-screen preview. The inline preview must be unmounted while this is shown
 *  (one native preview view at a time). */
export function FullscreenPreview({ status, visible, onClose, video, paused }: {
  status: StatusEvent | null; visible: boolean; onClose: () => void; video?: boolean; paused?: boolean;
}) {
  const { width, height } = useWindowDimensions();
  const { C } = useTheme();
  const landscape = width > height;
  const aspect = previewAspect(landscape);
  let w = width, h = width / aspect;
  if (h > height) { h = height; w = height * aspect; }
  return (
    <Modal visible={visible} animationType="fade" supportedOrientations={["portrait", "landscape"]} onRequestClose={onClose}>
      <View style={{ flex: 1, backgroundColor: C.previewBg, alignItems: "center", justifyContent: "center" }} onTouchStart={reportActivity}>
        {/* A tap on the paused panel resumes through this view's onTouchStart. */}
        {visible ? <Preview status={status} landscape={landscape} width={w} height={h} onFullscreen={onClose} fullscreen
          video={video} paused={paused} /> : null}
      </View>
    </Modal>
  );
}
