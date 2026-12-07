# Author: Sawyer
# Last Updated: 12/7/26
# Purpose: Visualizes data from the sensors

import os
import pyvista as pv
import pyvistaqt as pvqt
import numpy as np
import trimesh
import math
import csv
import tkinter as tk
from tkinter import filedialog
import vtk
import sys
from qtpy.QtWidgets import QApplication
from sensor_stream import SensorHub

# Start sensor hub to allow interfacing with sensor_stream
hub = SensorHub()
hub.start()

## -- File functions --

# open csv file(s)
def select_file():
    initial_dir = os.path.abspath("../Data/")
    file_path = filedialog.askopenfilename(
            title="Select a file",
            filetypes=(("CSV files", "*.csv"), ("All files", "*.*")),
            initialdir = initial_dir
    )
    if file_path:
        return file_path

#RETIRED live now
# --- Data Loading ---
# def load_quat_csv(path):
#     """Load BNO055 w,x,y,z CSV -> list of normalized world quaternions."""
#     out = []
#     with open(path, 'r') as f:
#         reader = csv.reader(f, delimiter=",")
#         header = next(reader, None)          # skip 'wW,wX,wY,wZ' header!
#         for i, row in enumerate(reader):
#             if not row or len(row) < 4:
#                 continue                      # handles blank lines
#             try:
#                 q = np.array([float(v) for v in row[:4]])
#             except ValueError:
#                 print(f"bad data at row {i+2}: {row}")
#                 continue
#             n = np.linalg.norm(q)
#             if n < 1e-6:
#                 continue
#             out.append(q / n)
#     return out


# ---------- Quaternion math (numpy only, no scipy dependency) ----------
def q_normalize(q):
    n = np.linalg.norm(q)
    if n < 1e-12:
        return np.array([1.0, 0.0, 0.0, 0.0])
    return q / n

# define multiplication as hamilton product
def q_mul(a, b):
    """Hamilton product, q = (w, x, y, z)."""
    aw, ax, ay, az_ = a
    bw, bx, by, bz = b
    return np.array([
        aw*bw - ax*bx - ay*by - az_*bz,
        aw*bx + ax*bw + ay*bz - az_*by,
        aw*by - ax*bz + ay*bw + az_*bx,
        aw*bz + ax*by - ay*bx + az_*bw,
    ])

def q_conj(q):
    return np.array([q[0], -q[1], -q[2], -q[3]])

def q_rotate(q, v):
    """Rotate vector v by quaternion q."""
    vq = np.array([0.0, v[0], v[1], v[2]])
    return q_mul(q_mul(q, vq), q_conj(q))[1:]

def q_slerp(a, b, t):
    """Shortest-path spherical interpolation -> constant-length limbs."""
    a, b = q_normalize(a), q_normalize(b)
    d = float(np.dot(a, b))
    if d < 0.0:            # take shortest arc
        b = -b
        d = -d
    if d > 0.9995:         # nearly identical -> lerp is fine
        r = a + t * (b - a)
        return q_normalize(r)
    theta_0 = np.arccos(d)
    theta = theta_0 * t
    s0 = np.sin(theta_0 - theta) / np.sin(theta_0)
    s1 = np.sin(theta) / np.sin(theta_0)
    return q_normalize(s0 * a + s1 * b)

#get quaternion from euler angle
def quat_from_euler(roll, pitch, yaw):
    """ZYX intrinsic, radians -> (w,x,y,z)"""
    cr, sr = np.cos(roll/2),  np.sin(roll/2)
    cp, sp = np.cos(pitch/2), np.sin(pitch/2)
    cy, sy = np.cos(yaw/2),   np.sin(yaw/2)
    return np.array([
        cy*cp*cr + sy*sp*sr,
        cy*cp*sr - sy*sp*cr,
        cy*sp*cr + sy*cp*sr,
        sy*cp*cr - cy*sp*sr,
    ])

#quaternions to euler angles
def quat_to_euler(q):
    """Convert quaternion (w,x,y,z) to ZYX Euler angles (yaw, pitch, roll) in radians."""
    w, x, y, z = q
    # Roll (X-axis rotation)
    sinr_cosp = 2 * (w * x + y * z)
    cosr_cosp = 1 - 2 * (x * x + y * y)
    roll = np.arctan2(sinr_cosp, cosr_cosp)
    
    # Pitch (Y-axis rotation)
    sinp = 2 * (w * y - z * x)
    pitch = np.arcsin(np.clip(sinp, -1, 1))
    
    # Yaw (Z-axis rotation)
    siny_cosp = 2 * (w * z + x * y)
    cosy_cosp = 1 - 2 * (y * y + z * z)
    yaw = np.arctan2(siny_cosp, cosy_cosp)
    
    return yaw, pitch, roll  # Z, Y, X order

# matrix math 
def q_to_matrix(q):
    w, x, y, z = q_normalize(q)
    return np.array([
        [1-2*(y*y+z*z),   2*(x*y-w*z),   2*(x*z+w*y)],
        [  2*(x*y+w*z), 1-2*(x*x+z*z),   2*(y*z-w*x)],
        [  2*(x*z-w*y),   2*(y*z+w*x), 1-2*(x*x+y*y)],
    ])

def place_actor(actor, pos, q_rot=None):
    if q_rot is None:
        q_rot = np.array([1.0, 0.0, 0.0, 0.0])   # identity: translate only

    w = float(q_rot[0])
    v = np.asarray(q_rot[1:], dtype=float)
    s = float(np.linalg.norm(v))
    if s < 1e-9:
        angle, axis = (180.0, (1.0, 0.0, 0.0)) if w < 0 else (0.0, (1.0, 0.0, 0.0))
    else:
        angle = float(np.degrees(2.0 * np.arctan2(s, w)))
        axis = tuple(v / s)

    xf = vtk.vtkTransform()
    xf.Translate(pos[0], pos[1], pos[2])  # translation first
    xf.RotateWXYZ(angle, *axis)             # then rotation
    actor.SetUserTransform(xf)


# -- Code: Load data, create geometry, define animation logic, display everything

# OLD Load Quaternion Data from csv files 
# print("Select Shoulder CSV...")
# # shoulder_file = select_file()
# shoulder_file = r"C:\Users\storm\Documents\Python\H-stem\test_shoulder.csv"
# shoulder_quats_list = load_quat_csv(shoulder_file)

# print("Select Elbow CSV...")
# # elbow_file = select_file()
# elbow_file = r"C:\Users\storm\Documents\Python\H-stem\test_elbow.csv"
# elbow_quats_list = load_quat_csv(elbow_file)

# print("Select Wrist CSV...")
# # wrist_file = select_file()
# wrist_file = r"C:\Users\storm\Documents\Python\H-stem\test_wrist.csv"
# wrist_quats_list = load_quat_csv(wrist_file)

# # Check if data loaded!
# if not (shoulder_quats_list and elbow_quats_list and wrist_quats_list):
#     raise ValueError("Not enough data loaded. Please select valid CSV files.")

#RETIRED
# Combine frames into list (WARN if not all same length for each data file)
# lens = [len(shoulder_quats_list), len(elbow_quats_list), len(wrist_quats_list)]
# print(f"INFO: sample counts S/E/W = {lens}")
# if len(set(lens)) != 1:
#     print(f"WARN: unequal lengths; truncating all to {min(lens)} frames")
# frames = list(zip(shoulder_quats_list, elbow_quats_list, wrist_quats_list))
# num_frames = len(frames)

# --- Geometry Creation ---

# Ball joints

# Body Constants (in meters) arms+racket
UPPER_ARM_LENGTH = 0.4 # average male 0.426
FOREARM_LENGTH = 0.245 # average male - 0.254 female: 0.235
RACKET_LENGTH = 0.69 #standard tennis racket size 0.686 - 0.699
RACKET_HANDLE_LENGTH = 0.19 # standard handle length (rest is 0.5 then)
RACKET_HEAD_RADIUS = 0.12

# Body constants cont.
#avg hip width: male/female: 29.1cm/29.6cm we'll just take 0.29m as our width of body cylinder
BODY_WIDTH = 0.29
BODY_LENGTH = 0.42 # men/w 0.457/0.4 (hip to neck) (from c7 vertebra to bottom of the neck)
HEAD_RADIUS = 0.11 # head chin to top: men/w 0.231/0.218 (I took 0.22/2 = 0.11 for radius)
SHOULDER_HEIGHT = 1.20 # average shoulder height of male/female: 1.24 m to 1.445 m/1.24 m to 1.33 m

#Legs
LEG_LENGTH = 0.8 #hip to floor: 0.83/0.79 m/w
LEG_RADIUS = 0.06 # (REDUCED) 0.08 is for a thigh circumference of 0.5m

# Fixed shoulder position (above Origin (+z))
SHOULDER_POS = np.array([0, -BODY_WIDTH/2 - 0.02, SHOULDER_HEIGHT]) 

# ---------- Colors ----------
SKIN  = "#f4c9a0"
SHIRT = "white"
PANTS = "#2f4b8f"
HAIR  = "#4a2e1b"
SHOES = "white"

RES = 64  # smoothness of spheres/cylinders

def capsule_parts(x, y, z_bottom, z_top, r):
    """Vertical cylinder with rounded ends. z_bottom/z_top are the extreme points."""
    zb, zt = z_bottom + r, z_top - r
    return [
        pv.Cylinder(center=(x, y, (zb + zt) / 2), direction=(0, 0, 1),
                    radius=r, height=zt - zb, resolution=RES, capping=False),
        pv.Sphere(radius=r, center=(x, y, zb), theta_resolution=RES, phi_resolution=RES),
        pv.Sphere(radius=r, center=(x, y, zt), theta_resolution=RES, phi_resolution=RES),
    ]

TORSO_TOP = SHOULDER_HEIGHT + 0.08
HEAD_Z = TORSO_TOP + HEAD_RADIUS - 0.04      # head sits right on the torso, no neck
head_center = np.array([0.0, 0.0, HEAD_Z])

parts = []   # list of (mesh, color)

# Torso
parts += [(m, SHIRT) for m in capsule_parts(0, 0, LEG_LENGTH, TORSO_TOP, BODY_WIDTH / 2)]

# Legs + feet (feet point +X, the direction he's facing)
hip_y = BODY_WIDTH / 2 - LEG_RADIUS
for y in (-hip_y, hip_y):
    parts += [(m, PANTS) for m in capsule_parts(0, y, 0.04, LEG_LENGTH + 0.1, LEG_RADIUS)]
    #feet -> ellipsoids
    foot = pv.ParametricEllipsoid(xradius=0.12, yradius=LEG_RADIUS * 1.1, zradius=0.045)
    foot.translate((0.04, y, 0.045), inplace=True)
    parts.append((foot, SHOES))

# Head
parts.append((pv.Sphere(radius=HEAD_RADIUS, center=head_center,
                        theta_resolution=RES, phi_resolution=RES), SKIN))

# Eyes (on the +X side of the head)
for az in (-22, 22):
    a = np.radians(az)
    eye = pv.ParametricEllipsoid(xradius=0.008, yradius=0.012, zradius=0.022)
    eye.translate(head_center + HEAD_RADIUS * 0.99 * np.array([np.cos(a), np.sin(a), 0.02]),
                  inplace=True)
    parts.append((eye, "black"))

# Hair: a slightly bigger, open-bottomed sphere cap. Lower end_phi = higher hairline
hair = pv.Sphere(radius=HEAD_RADIUS * 1.06, center=head_center + np.array([-0.012, 0, 0.012]),
                 end_phi=75, theta_resolution=RES, phi_resolution=RES)
parts.append((hair, HAIR))

# Joint markers (same color as the arms so the limbs look like one smooth piece)
shoulder_sphere = pv.Sphere(radius=0.038, theta_resolution=RES, phi_resolution=RES)
elbow_sphere    = pv.Sphere(radius=0.032, theta_resolution=RES, phi_resolution=RES)
wrist_sphere    = pv.Sphere(radius=0.040, theta_resolution=RES, phi_resolution=RES)  # the "hand"
#Left arm
Lshoulder_sphere = pv.Sphere(radius=0.038, theta_resolution=RES, phi_resolution=RES)
Lelbow_sphere    = pv.Sphere(radius=0.032, theta_resolution=RES, phi_resolution=RES)
Lwrist_sphere    = pv.Sphere(radius=0.040, theta_resolution=RES, phi_resolution=RES)  # the "hand"

# 1. Figure (Lines + Shapes)
# Arms -> line + tube
ARM_RADIUS = 0.03
upper_arm = pv.Line((0, 0, 0), (UPPER_ARM_LENGTH, 0, 0)).tube(radius=ARM_RADIUS, n_sides=32, capping=True)
forearm   = pv.Line((0, 0, 0), (FOREARM_LENGTH, 0, 0)).tube(radius=ARM_RADIUS * 0.8, n_sides=32, capping=True)
#Left arm
Lupper_arm = pv.Line((0, 0, 0), (UPPER_ARM_LENGTH, 0, 0)).tube(radius=ARM_RADIUS, n_sides=32, capping=True)
Lforearm   = pv.Line((0, 0, 0), (FOREARM_LENGTH, 0, 0)).tube(radius=ARM_RADIUS * 0.8, n_sides=32, capping=True)

# Legs -> Cylinders Center (0, y, z) y should be end of torso (add spheres at knees?) 
# left_leg = pv.Cylinder(center=(0, -BODY_WIDTH/2 + LEG_RADIUS, LEG_LENGTH/2), direction = (0, 0, 1), radius=LEG_RADIUS, height=LEG_LENGTH)  
# right_leg = pv.Cylinder(center=(0, BODY_WIDTH/2 - LEG_RADIUS, LEG_LENGTH/2), direction = (0, 0, 1), radius=LEG_RADIUS, height=LEG_LENGTH) 

# --- Animation Logic ---

REST_DIR = np.array([1.0, 0.0, 0.0])   # limb points +X when unrotated

# Compute positions from quaternions
def compute_positions(q_shoulder, q_elbow, q_wrist):
    """Each argument is that segment's world orientation (no chaining needed)."""
    elbow_pos  = SHOULDER_POS + UPPER_ARM_LENGTH * q_rotate(q_shoulder,  REST_DIR)
    wrist_pos  = elbow_pos    + FOREARM_LENGTH   * q_rotate(q_elbow,   REST_DIR)
    racket_end = wrist_pos    + RACKET_LENGTH    * q_rotate(q_wrist, REST_DIR)
    return elbow_pos, wrist_pos, racket_end, q_wrist

# Orientation of each segment during the first 30 reference samples.
# Each quaternion rotates the model's rest frame (+X along the limb) into that pose.
# MUST have starting pose be: arm and racket hanging straight down (+90° about Y takes +X to -Z).
IDENTITY = np.array([1.0, 0.0, 0.0, 0.0])
POSE = {
    'shoulder': IDENTITY,
    'elbow':    IDENTITY,
    'wrist':    IDENTITY,
}

def apply_reference(frames, refs):
    """Absolute sensor quats -> segment orientations, starting from POSE."""
    names = ('shoulder', 'elbow', 'wrist')
    return [tuple(q_normalize(q_mul(q_mul(q, q_conj(refs[n])), POSE[n]))
                  for q, n in zip(f, names))
            for f in frames]

# Rotation from the sensors' world frame (compass heading) to your scene's +X-forward frame.
# Start at 0, then tune if swings go sideways.
WORLD_YAW = 0.0
Q_YAW = quat_from_euler(0, 0, WORLD_YAW)
NAMES = ('shoulder', 'elbow', 'wrist')

#Single fram version for live visualization
def apply_reference_one(raw, refs):
    out = []
    for q, n in zip(raw, NAMES):
        d = q_mul(q, q_conj(refs[n]))                    # world-frame change since the reference
        d = q_mul(q_mul(Q_YAW, d), q_conj(Q_YAW))        # re-express in scene frame
        out.append(q_normalize(q_mul(d, POSE[n])))
    return tuple(out)

def capture_reference(frames, n=30):
    """Mean of first n samples, hemisphere-aligned."""
    refs = {}
    for i, name in enumerate(('shoulder', 'elbow', 'wrist')):
        qs = [f[i] for f in frames[:n]]
        ref0 = qs[0]
        aligned = [q if np.dot(q, ref0) >= 0 else -q for q in qs]
        q = np.mean(aligned, axis=0)
        refs[name] = q / np.linalg.norm(q)
    return refs

# Run reference functions
# refs = capture_reference(frames)
# frames = apply_reference(frames, refs)
# print("INFO: reference captured from first", len(frames[:30]), "samples")

# --- Setup PyVista ---
plotter = pvqt.BackgroundPlotter()
plotter.window_size = (1200, 800) # Set window size

# Add Meshes 
# Static body parts
for mesh, color in parts:
    plotter.add_mesh(mesh, color=color, smooth_shading=True)

# Right arm (animated)
upper_arm_actor = plotter.add_mesh(upper_arm, color="black", smooth_shading=True, name="R_UpperArm")
forearm_actor   = plotter.add_mesh(forearm,   color="black", smooth_shading=True, name="R_Forearm")
shoulder_actor  = plotter.add_mesh(shoulder_sphere, color="white", smooth_shading=True, name="R_Shoulder")
elbow_actor     = plotter.add_mesh(elbow_sphere,    color="white", smooth_shading=True, name="R_Elbow")
wrist_actor     = plotter.add_mesh(wrist_sphere,    color="white", smooth_shading=True, name="R_Wrist")

# Left arm (static, hanging at his side)
Lupper_arm_actor = plotter.add_mesh(Lupper_arm, color="black", smooth_shading=True, name="L_UpperArm")
Lforearm_actor   = plotter.add_mesh(Lforearm,   color="black", smooth_shading=True, name="L_Forearm")
Lshoulder_actor  = plotter.add_mesh(Lshoulder_sphere, color="white", smooth_shading=True, name="L_Shoulder")
Lelbow_actor     = plotter.add_mesh(Lelbow_sphere,    color="white", smooth_shading=True, name="L_Elbow")
Lwrist_actor     = plotter.add_mesh(Lwrist_sphere,    color="white", smooth_shading=True, name="L_Wrist")
# Left arm pose: hanging straight down.
# +90° about Y takes +X to -Z (same convention as your POSE comment).
LEFT_SHOULDER_POS = np.array([0, BODY_WIDTH/2 + 0.02, SHOULDER_HEIGHT])   # mirror of the right shoulder (+Y is his left)
Q_DOWN = np.array([np.cos(np.pi/4), 0.0, np.sin(np.pi/4), 0.0])

L_ELBOW_POS = LEFT_SHOULDER_POS + UPPER_ARM_LENGTH * q_rotate(Q_DOWN, REST_DIR)
L_WRIST_POS = L_ELBOW_POS       + FOREARM_LENGTH   * q_rotate(Q_DOWN, REST_DIR)

place_actor(Lupper_arm_actor, LEFT_SHOULDER_POS, Q_DOWN)
place_actor(Lforearm_actor,   L_ELBOW_POS,       Q_DOWN)
place_actor(Lshoulder_actor,  LEFT_SHOULDER_POS, None)
place_actor(Lelbow_actor,     L_ELBOW_POS,       None)
place_actor(Lwrist_actor,     L_WRIST_POS,       None)

# Add Racket
# Racket Geometry (Loaded from model found on Sketchfab
racket_mesh = pv.get_reader(r"tennisracket_model4k.glb").read().combine().extract_surface()
racket_mesh.rotate_x(90, inplace=True)   # glTF Y-up -> this is Z-up
b = racket_mesh.bounds
s = RACKET_LENGTH / (b[1] - b[0])
racket_mesh.scale(s, inplace=True)
racket_mesh.translate([-b[0]*s, -(b[2]+b[3])/2*s, -(b[4]+b[5])/2*s], inplace=True)
racket_actor = plotter.add_mesh(racket_mesh, smooth_shading=True, name="Racket")
scene = trimesh.load(r"tennisracket_model4k.glb", force='scene')

# ---------- Tennis court ----------
# Real dimensions (m). Avatar stands at the origin facing +X, just behind the baseline.
COURT_LEN, DOUBLES_W, SINGLES_W = 23.77, 10.97, 8.23
SERVICE_DIST = 6.40                      # service line to net
BASELINE_X = 0.6                         # near baseline sits just in front of the avatar
FAR_X = BASELINE_X + COURT_LEN
NET_X = BASELINE_X + COURT_LEN / 2
LINE_W = 0.05

def flat_rect(x0, x1, y0, y1, z):
    return pv.Plane(center=((x0 + x1) / 2, (y0 + y1) / 2, z), direction=(0, 0, 1),
                    i_size=abs(x1 - x0), j_size=abs(y1 - y0))

# Ground (green surround), court surface (blue), then white lines on top.
# Small z offsets keep the layers from flickering into each other.
plotter.add_mesh(flat_rect(-30, 60, -30, 30, 0.000), color="#3f7d4e")
plotter.add_mesh(flat_rect(BASELINE_X - 5, FAR_X + 5, -DOUBLES_W/2 - 3, DOUBLES_W/2 + 3, 0.004), color="#2f6fb0")

line_meshes = []
def line(x0, x1, y0, y1):
    line_meshes.append(flat_rect(x0, x1, y0, y1, 0.008))

hw, sw, h = DOUBLES_W / 2, SINGLES_W / 2, LINE_W / 2
line(BASELINE_X - h, BASELINE_X + h, -hw, hw)            # near baseline
line(FAR_X - h, FAR_X + h, -hw, hw)                      # far baseline
for y in (-hw, hw, -sw, sw):                             # doubles + singles sidelines
    line(BASELINE_X, FAR_X, y - h, y + h)
for x in (NET_X - SERVICE_DIST, NET_X + SERVICE_DIST):   # service lines
    line(x - h, x + h, -sw, sw)
line(NET_X - SERVICE_DIST, NET_X + SERVICE_DIST, -h, h)  # center service line

plotter.add_mesh(pv.merge(line_meshes), color="white")

# Net + posts
NET_H, POST_Y = 0.99, DOUBLES_W / 2 + 0.91
plotter.add_mesh(pv.Box(bounds=(NET_X - 0.01, NET_X + 0.01, -POST_Y, POST_Y, 0.05, NET_H)),
                 color="#dddddd", opacity=0.55)
plotter.add_mesh(pv.Box(bounds=(NET_X - 0.015, NET_X + 0.015, -POST_Y, POST_Y, NET_H - 0.06, NET_H)),
                 color="white")                           # white top tape
for y in (-POST_Y, POST_Y):
    plotter.add_mesh(pv.Cylinder(center=(NET_X, y, 0.55), direction=(0, 0, 1),
                                 radius=0.04, height=1.1, resolution=32), color="#333333")

# Sky gradient (bottom color first, then top)
plotter.set_background("#dff1ff", top="#4d94e0")

refs = None
capture_buf = None
recording = False
tick = 0

Q_YAW = {n: quat_from_euler(0, 0, WORLD_YAW) for n in NAMES}   # replaces the single Q_YAW

def apply_reference_one(raw, refs):
    out = []
    for q, n in zip(raw, NAMES):
        d = q_mul(q, q_conj(refs[n]))
        d = q_mul(q_mul(Q_YAW[n], d), q_conj(Q_YAW[n]))
        out.append(q_normalize(q_mul(d, POSE[n])))
    return tuple(out)

def calibrate_yaw():
    global Q_YAW
    if refs is None:
        print("WARN: press g first")
        return
    raw = hub.get_latest()
    if raw is None:
        return
    new = {}
    for q, n in zip(raw, NAMES):
        d = q_mul(q, q_conj(refs[n]))
        if d[0] < 0:
            d = -d
        ax, ay = d[1], d[2]
        if np.hypot(ax, ay) < 0.3:
            print(f"WARN: {n} didn't rotate enough, raise the whole arm straight up and hold")
            return
        new[n] = quat_from_euler(0, 0, np.arctan2(-1.0, 0.0) - np.arctan2(ay, ax))
    Q_YAW = new
    print("INFO: per-sensor yaw set")

plotter.add_key_event('y', calibrate_yaw)

## function to start data capture
def start_capture():
    global capture_buf
    capture_buf = []
    print("INFO: capturing reference, hold the start pose...")

# function to start recording
def toggle_record():
    global recording
    if not recording:
        hub.start_recording(); recording = True
        print("INFO: recording...")
    else:
        hub.stop_and_save(); recording = False

# using g and l you can caption and record
plotter.add_key_event('g', start_capture)    # "go": capture the reference pose
plotter.add_key_event('l', toggle_record)    # "log": start/stop recording

# --- Animation Loop ---
frame_index = 0
interpolation_index = 0

def update_scene():
    global refs, capture_buf, tick
    tick += 1
    if tick % 30 == 0:
        plotter.add_text(hub.status_text() + ("\nREC" if recording else ""),
                         position='upper_left', font_size=9, name="status")

    raw = hub.get_latest()
    if raw is None:
        return                                   # wait until all 3 sensors are live

    if capture_buf is not None:
        capture_buf.append(raw)
        if len(capture_buf) >= 30:
            refs = capture_reference(capture_buf, n=30)
            capture_buf = None
            print("INFO: reference captured")

    # Before the first capture, show the arm in the start pose
    s_ang, e_ang, w_ang = apply_reference_one(raw, refs) if refs else (IDENTITY,)*3

    elbow_pos, wrist_pos, racket_end, q_racket = compute_positions(s_ang, e_ang, w_ang)
    
    # Update Line Geometry (Vertices)
    # Upper Arm and Forearm Shoulder
    place_actor(upper_arm_actor, SHOULDER_POS, s_ang)
    place_actor(forearm_actor,   elbow_pos,    e_ang)

    
    # Update Markers
    place_actor(shoulder_actor, SHOULDER_POS, None)
    place_actor(elbow_actor, elbow_pos, None)
    place_actor(wrist_actor, wrist_pos, None)
    
    # Update Racket Position
    place_actor(racket_actor, wrist_pos, q_racket)

    # Move to next frame
    plotter.update()

## camera angle
plotter.camera_position = [(2.5, 3.0, 1.6),   # where the camera is
                           (0,  0.0, 1.0),   # what it looks at
                           (0, 0, 1)]          # up direction
# Start the loop
# interval in milliseconds (16ms = roughly 60 FPS)
plotter.add_callback(update_scene, interval=16)
plotter.show()
app = QApplication.instance() or QApplication(sys.argv)
sys.exit(app.exec_())