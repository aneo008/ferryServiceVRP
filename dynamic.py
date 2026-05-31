"""Real-time tracker. Reads timetables, interpolates ferry positions, and trims served bookings from the queue."""

from ast import literal_eval
from utils import Locations, TOUR_START_MIN, TOUR_DURATION_MIN

import os
import pandas as pd

# Reads outputs
def reader(file):
    # Obtain orders, can replace later, no need to save to csav
    dirName = os.path.dirname(os.path.abspath(__file__))
    if file == 'mainQ':
        mainQ_path = os.path.join(dirName, 'outputs/logs/mainQ.csv')
        if os.path.exists(mainQ_path):
            try:
                mainQ = pd.read_csv(mainQ_path, encoding='utf-8', on_bad_lines='warn')
            except Exception:
                mainQ = None
        else:
            mainQ = pd.read_csv(os.path.join(dirName, 'datasets/{}.csv'.format('order')), encoding='utf-8', on_bad_lines='warn')
            
    else:
        mainQ = pd.read_csv(os.path.join(dirName, 'datasets/{}.csv'.format(file)), encoding='utf-8', on_bad_lines='warn')

    # Obtain timetable data, can replace later, no need to save to csav
    timetable = {}
    for tour in range(4):
        try:
            timetable[tour] = pd.read_csv(
                os.path.join(dirName, 'outputs/logs/raw_Timetable_{}.csv'.format(tour)), encoding='latin1', on_bad_lines='warn')
        except (FileNotFoundError, Exception):
            continue

    return mainQ, timetable

# Estimate coordinates of launch
def estCor(time_now,launch_etd,tour,i,etd,timetable,cur):
    interp_factor = (time_now - launch_etd[tour][i][etd]) / (launch_etd[tour][i][etd+1] - launch_etd[tour][i][etd])
    diff_coor = [Locations[timetable[tour].iloc[i,etd+1][0]][x] - Locations[cur][x] for x in range(2)]
    mul_coor = [interp_factor * diff_coor[y] for y in range(2)]
    est_coor = [round(mul_coor[z]) + Locations[cur][z] for z in range(2)]
    return est_coor

# Converts string '[list]' to [list]
def convert_to_list(timetable, fleetsize):
    if type(timetable) != dict:
        timetable = {0:timetable}
    for tour in timetable:
        for i in range (fleetsize):
            try:
                for j in range(len(timetable[tour].iloc[0])):
                    try:
                        timetable[tour].iloc[i,j] = literal_eval(timetable[tour].iloc[i,j])
                    except (ValueError, TypeError):
                        pass
            except (KeyError, AttributeError):
                for j in range(len(timetable.iloc[0])):
                    try:
                        timetable.iloc[i,j] = literal_eval(timetable.iloc[i,j])
                    except (ValueError, TypeError):
                        pass                
    return timetable

# Code for dynamic element
def dynamic(file, fleetsize, time_now):
    # Run optimiser
    mainQ,timetable = reader(file)
    
    # To change when implement server to detect for change rather than looping
    launch_route = {}
    launch_location = {}
    launch_etd = {}

    # Convert list entries in pandas from string to list
    timetable = convert_to_list(timetable, fleetsize)
    
    # Running through all the tours 
    for tour in timetable:
        launch_route[tour]={}
        launch_etd[tour] = {}
        launch_location[tour] = {}
        # Running through all launches
        for i in range(fleetsize):
            # Calculating Launch i ETD for all tours
            launch_etd[tour][i] = []
            for j in range(len(timetable[tour].iloc[0])):
                if timetable[tour].iloc[i,j][2] == 'NA':
                    launch_etd[tour][i].append(timetable[tour].iloc[i,j][1]) # ETA back to port
                    break
                elif timetable[tour].iloc[i,j][1] == 'NA':
                    launch_etd[tour][i].append(timetable[tour].iloc[i,j][2]) # ETD from port
                else:
                    launch_etd[tour][i].append(timetable[tour].iloc[i,j][2])

            # Find the last ETD that has passed to determine where the launch currently is
            for etd in range(len(launch_etd[tour][i])):
                try:
                    if launch_etd[tour][i][etd] > time_now:
                        # If even the first (departure) ETD is still in the future — e.g. an
                        # upcoming tour viewed before it starts — the launch is still at its
                        # origin port (cell 0). Clamp at 0 so we never index iloc[-1], which
                        # is a trailing NaN for an idle launch's shorter row.
                        etd = max(etd - 1, 0)
                        launch_location[tour][i] = [timetable[tour].iloc[i, etd][0]]
                        break
                    elif etd == len(launch_etd[tour][i]) - 1:
                        launch_location[tour][i] = ['Returned']
                except (KeyError, IndexError):
                    continue
            
            # Calculating launch route
            launch_route[tour][i] = []
            for zone in range(len(timetable[tour].iloc[i])):
                try:  # Only if it is a list, since some cells are empty strings
                    launch_route[tour][i].append(timetable[tour].iloc[i,zone][0])
                except (TypeError, IndexError):
                    pass
            
            # Only calculate launch info for current tour
            if (TOUR_START_MIN + TOUR_DURATION_MIN * tour) <= time_now <= (TOUR_START_MIN + TOUR_DURATION_MIN * (tour+1)):
                # Calculate estimated coordinates
                cur = launch_location[tour][i][0]

                if cur == 'Returned': # Check if launch has returned, if yes, append port coordinates
                    launch_location[tour][i].append(Locations[timetable[tour].iloc[i,0][0]])
                else:
                    est_coor = estCor(time_now,launch_etd,tour,i,etd,timetable,cur)
                    launch_location[tour][i].append(est_coor)
            
            # Removing bookings from mainQ for zones served
            if mainQ is not None:
                for v in range(len(launch_route[tour][i])):
                    b_in = mainQ[(mainQ.Zone == launch_route[tour][i][v])].index
                    if (launch_etd[tour][i][v] <= time_now):
                        mainQ = mainQ.drop(b_in)
                    mainQ.to_csv(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'outputs/logs/mainQ.csv'), encoding='utf-8', index=False)

    # Convert min in timetable to hr
    for tour in timetable:
        for i in range(fleetsize):
            for j in range(len(timetable[tour].iloc[i])):
                try:
                    for k in range(3):
                        try:
                            t = int(timetable[tour].iloc[i,j][k])
                            hr = str(t // 60).rjust(2,'0')
                            m = str(t % 60).rjust(2,'0')
                            timetable[tour].iloc[i,j][k] = ("{}:{}".format(hr,m))
                        except (TypeError, ValueError):
                            continue
                except (TypeError, IndexError):
                    continue

    return timetable, launch_location, launch_etd, launch_route

def main():
    file = 'order'
    fleetsize = 5
    time_now = TOUR_START_MIN + 50  # 50 minutes into the first tour
    dynamic(file, fleetsize, time_now)

# Run main code
if __name__ == '__main__':

    try:
        main()
    except KeyboardInterrupt:
        pass
    finally:
        print('\ndone.')
