import Foundation
import IOKit.hid

// The call button of any USB speakerphone or headset as the talk button, without taking control of its mute or
// volume buttons.
let TELEPHONY = 0x0b, HOOK_SWITCH = 0x20  // from the USB HID usage tables: every call button reports as these

final class CallButton {
    let manager = IOHIDManagerCreate(kCFAllocatorDefault, 0)
    var onPress: () -> Void = {}
    var onStatus: (String) -> Void = { _ in }
    private var lastPress = Date.distantPast

    func start() {
        let match = [kIOHIDDeviceUsagePageKey: TELEPHONY] as CFDictionary
        IOHIDManagerSetDeviceMatching(manager, match)
        let ref = Unmanaged.passUnretained(self).toOpaque()
        IOHIDManagerRegisterDeviceMatchingCallback(manager, { ctx, result, _, _ in
            let button = Unmanaged<CallButton>.fromOpaque(ctx!).takeUnretainedValue()
            button.onStatus(result == kIOReturnSuccess ? "Call button connected" : "Call button unavailable")
        }, ref)
        IOHIDManagerRegisterDeviceRemovalCallback(manager, { ctx, _, _, _ in
            Unmanaged<CallButton>.fromOpaque(ctx!).takeUnretainedValue().onStatus("Call button disconnected")
        }, ref)
        IOHIDManagerRegisterInputValueCallback(manager, { ctx, _, _, value in
            let element = IOHIDValueGetElement(value)
            guard IOHIDElementGetUsagePage(element) == TELEPHONY, IOHIDElementGetUsage(element) == HOOK_SWITCH,
                  IOHIDValueGetIntegerValue(value) != 0 else { return }
            let button = Unmanaged<CallButton>.fromOpaque(ctx!).takeUnretainedValue()
            guard Date().timeIntervalSince(button.lastPress) > 0.45 else { return }
            button.lastPress = Date()
            button.onPress()
        }, ref)
        IOHIDManagerScheduleWithRunLoop(manager, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
        if IOHIDManagerOpen(manager, 0) != kIOReturnSuccess { onStatus("Call button access unavailable") }
    }
}
