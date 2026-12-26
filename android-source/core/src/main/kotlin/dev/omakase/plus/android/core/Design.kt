package dev.omakase.plus.android.core

/**
 * The values of DESIGN.md and static/core.css for both screen modules.
 * Colours are sRGB ARGB, converted from the oklch values there.
 */
object Design {
    const val BACKGROUND = 0xFF0B0A0F
    const val SURFACE = 0xFF14131A
    const val RAISED = 0xFF1D1C25
    const val LINE = 0x2EFFFFFFL
    const val TEXT = 0xFFF4F4F8
    const val TEXT_SOFT = 0xFFC2C1CB
    const val TEXT_QUIET = 0xFF9B99A7

    /** Violet means "yours": your next action. One violet button per screen. */
    const val VIOLET = 0xFF6D44D1
    const val ON_VIOLET = 0xFFFFFFFF
    const val LILAC = 0xFFC6B6FD

    /** Amber and red only report a real state. */
    const val WARN = 0xFFF3C264
    const val BAD = 0xFFFC7E78

    // Type sizes in sp (--t-xs to --t-5xl).
    const val TYPE_XS = 13
    const val TYPE_SM = 14
    const val TYPE_MD = 15
    const val TYPE_LG = 17
    const val TYPE_XL = 20
    const val TYPE_2XL = 24
    const val TYPE_3XL = 31
    const val TYPE_4XL = 42
    const val TYPE_5XL = 54

    // Corner radii in dp.
    const val RADIUS_SM = 6
    const val RADIUS_MD = 10
    const val RADIUS_LG = 14
}
